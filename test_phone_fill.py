"""The phone page saves songs for offline by itself (m.html fill()): never the phone full (a share of the browser's
quota, 1 GB of it always left, 300 MB at most when the browser won't say), never a song open or with edits not yet
sent made to go (read again before each one goes), an iPhone asked once, one pack and one sound get a song."""
import json, os, shutil, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
MB, GB = 1048576, 1024 ** 3

STUBS = r"""
let SIZE = 40 * 1048576, est = null, hooks = {}, gets = {pack: 0, aac: 0};
let store = {kv: {}, packs: {}, edits: []}, cache = new Map(), els = {};
let keepSay = '';
const keepOpen = () => {};  // (the keep-open line lives outside the block under test)
const clone = v => v === undefined ? v : JSON.parse(JSON.stringify(v));
const kv = async (k, d) => k in store.kv ? clone(store.kv[k]) : d;
const put = async (s, v, k) => { if (hooks.put) hooks.put(s, k, v); if (s === 'kv') store.kv[k] = clone(v); else store.packs[v.f] = v; };
const get = async (s, k) => store.packs[k];
const all = async s => store.edits.slice();
const caches = {open: async () => ({put: async (u, r) => { cache.set(u, r); }, delete: async u => cache.delete(u),
  match: async u => { const r = cache.get(u); return r && r.clone ? r.clone() : undefined; }})};
const AUDIO = 'crate-audio', enc = encodeURIComponent, aacUrl = f => '/m/aac?f=' + enc(f), PACK_WAIT = 1;
const api = async p => { gets.pack++; const f = decodeURIComponent(p.split('f=')[1]); if (hooks.pack) hooks.pack(f); return {f, wave: [1]}; };
const savePack = async p => { store.packs[p.f] = p; };
const fetch = async u => { gets.aac++; const f = decodeURIComponent(u.split('f=')[1]); if (hooks.aac) hooks.aac(f);
  if (hooks.status && hooks.status(f)) return new Response('{}', {status: hooks.status(f)});
  return new Response(new Uint8Array((hooks.real && hooks.real[f]) || sizes.get(f) || SIZE)); };
const navigator = {connection: {type: 'wifi'}, storage: {estimate: async () => { if (!est) throw new Error('no'); return est(); }}};
let renders = 0;
const document = {hidden: false, body: {classList: {contains: () => false}}}, render = () => { renders++; };
const $ = id => (els[id] = els[id] || {});
const full = e => e && e.name === 'QuotaExceededError', online = () => {}, persist = () => {};
let songs = [], lists = null, imports = [], taken = {}, cur = null, isOn = true, keeping = false;
let acct = '';
let HOME = 'the Mac', coming = 0, lined = 0;  // (the Mac line's own test is below: here only that it's asked again)
const many = n => Number(n || 0).toLocaleString('en-US'), macLine = () => { lined++; };
const used = () => Object.values(taken).reduce((a, b) => a + b, 0);
function reset(names, kept) {
  store = {kv: {}, packs: {}, edits: []}; cache = new Map(); hooks = {}; gets = {pack: 0, aac: 0};  // (els kept: the page's buttons)
  songs = names.map(f => ({f})); taken = {}; cur = null; navigator.connection = {type: 'wifi'}; navigator.standalone = true;
  sizes.clear();
  for (const f of kept || []) { taken[f] = SIZE; cache.set(aacUrl(f), 1); }
  store.kv.taken = clone(taken);
}
"""

# renewed() as a phone still runs it from a page kept before v2 (sw.js serves the kept page when the Mac is slow):
# frozen here, so the versions the Mac sends are checked against it for good
OLD_PAGE = r"""
async function oldRenewed() {
  const was = await kv('takenV', {}), now = {}, old = [];
  // (a version kept in the Mac's old form, size-mtime, counts as none yet: the new one is taken as it is, nothing goes)
  const known = v => v && !/^\d+-\d+$/.test(v) ? v : '';
  for (const s of songs) if (s.f in taken && s.v) { const k = known(was[s.f]); if (k && k !== s.v) old.push(s.f); else now[s.f] = k || s.v; }
  if (old.length) {
    const c = await caches.open(AUDIO).catch(() => null);
    for (const f of old) { if (c) await c.delete(aacUrl(f)).catch(() => {}); delete taken[f]; }
    await put('kv', taken, 'taken').catch(() => {});
  }
  for (const [f, v] of Object.entries(was)) if (!(f in now) && f in taken && !songs.some(s => s.f === f)) now[f] = v;
  await put('kv', now, 'takenV').catch(() => {});
}
"""

SCENARIOS = r"""
(async () => {
  const out = {}, MB = 1048576, GB = 1024 ** 3;
  out.budget = [budget({usage: 0, quota: 10 * GB}), budget({usage: 0, quota: 1.5 * GB}), budget({usage: 0, quota: 0.8 * GB}),
                budget(null, 10 * MB)];
  // the 1 GB floor: room for one song only, then it stops (nothing ranked lower to make way)
  reset(['a', 'b', 'c']); est = () => ({usage: 0.45 * GB + used(), quota: 1.5 * GB});
  await fill(); out.floor = {kept: Object.keys(taken), why: fillWhy, gets: clone(gets)};
  // the browser won't say: 300 MB at most
  reset('abcdefghij'.split('')); est = null;
  await fill(); out.blind = {kept: Object.keys(taken).length, bytes: used(), why: fillWhy, gets: clone(gets)};
  // the library's sizes plan the saving (not a guess): 200 + 40 + 50 MB fit 300 MB, each fetched once
  reset(['a', 'b', 'c']); est = null; sizes.set('a', 200 * MB); sizes.set('b', 40 * MB); sizes.set('c', 50 * MB);
  await fill(); out.sized = {kept: Object.keys(taken).sort(), bytes: used(), gets: clone(gets)};
  reset(['a', 'b', 'c']); est = null; sizes.set('a', 200 * MB); sizes.set('b', 40 * MB); sizes.set('c', 70 * MB);
  await fill(); out.sizedFull = {kept: Object.keys(taken).sort(), why: fillWhy, gets: clone(gets)};
  // made to go: c and d (ranked last) could make way for b, until d is opened and c edited mid-way
  for (const change of [false, true]) {
    reset(['a', 'b', 'c', 'd'], ['c', 'd']); store.kv.played = {a: 1};
    est = () => ({usage: used(), quota: GB + 125 * MB});
    if (change) hooks.pack = f => { if (f === 'a') { cur = {s: {f: 'd'}}; store.edits.push({f: 'c'}); } };
    await fill(); out[change ? 'pinned' : 'free'] = {kept: Object.keys(taken).sort(), why: fillWhy, cached: [...cache.keys()].length};
  }
  // an iPhone (no Wi-Fi to tell): asked once, nothing saved until Save
  reset(['a', 'b']); navigator.connection = undefined; est = () => ({usage: used(), quota: 50 * GB});
  await fill(); await storeLine();
  out.ask = {kept: Object.keys(taken).length, text: els['#store'].textContent, later: els['#later'].hidden, btn: els['#take'].textContent};
  await els['#take'].onclick();
  for (let i = 0; i < 500 && (filling || Object.keys(taken).length < 2); i++) await new Promise(r => setTimeout(r, 1));
  await storeLine();
  out.saved = {kept: Object.keys(taken).length, text: els['#store'].textContent, btn: els['#take'].textContent, later: els['#later'].hidden};
  reset(['a', 'b']); navigator.connection = undefined;
  await els['#later'].onclick(); await fill(); await storeLine();
  out.notNow = {kept: Object.keys(taken).length, asked: store.kv.fill, btn: els['#take'].textContent, later: els['#later'].hidden};
  reset(['a']); navigator.standalone = false; await put('kv', true, 'fill'); await storeLine();
  out.safari = els['#store'].textContent;  // (in Safari, not on the Home Screen: iOS may clear it after 7 days)
  // a browser that says only how fast (no type): it can't tell cellular, so it asks too
  reset(['a']); navigator.connection = {effectiveType: '4g', saveData: false}; est = () => ({usage: used(), quota: 50 * GB});
  await fill(); out.speedOnly = {kept: Object.keys(taken).length, on: await fillOn()};
  // out of room for a cue edit: Make room lets the last-ranked saved song go (never one open or edited)
  reset(['a', 'b', 'c'], ['a', 'b', 'c']); store.edits.push({f: 'c'}); renders = 0;
  out.room = {made: await makeRoom(1), kept: Object.keys(taken).sort(), renders};
  // songs gone from the library: a few let their saved sound go; most of them at once (a list come back short): none
  const day = () => { for (const f in store.kv.goneAt) if (store.kv.goneAt[f] > 0) store.kv.goneAt[f] -= 25 * 3600e3; };  // (a day goes by)
  const over = async () => { await fill(); day(); await fill(); };
  const ten = 'abcdefghij'.split(''); est = () => ({usage: used(), quota: 50 * GB});
  reset(ten.slice(0, 8), ten); await fill(); out.goneToday = Object.keys(taken).length;
  reset(ten.slice(0, 8), ten); await over(); out.goneFew = {kept: Object.keys(taken).sort(), cached: cache.size};
  reset([], ten); songs = [{f: 'zz'}]; await over(); day(); await fill(); out.goneAll = {kept: Object.keys(taken).filter(f => f !== 'zz').sort(), cached: [...cache.keys()].filter(u => !u.endsWith('zz')).length};
  reset(ten.slice(0, 7), ten); await over(); out.goneThree = Object.keys(taken).filter(f => ten.includes(f)).length;
  const many = [...Array(60)].map((_, i) => 's' + i);
  reset(many.slice(0, 49), many); await over(); out.goneEleven = Object.keys(taken).length;
  reset(many.slice(0, 50), many); await over(); out.goneTen = Object.keys(taken).length;
  // taken off one by one, more than ten in a day: the ones waiting their day don't hold each other (or a later one)
  // back, nor do ones held from a list that came back short; those stay, and count again once the list has had them
  reset(many, many); const off = async k => { songs = many.slice(0, k).map(f => ({f})); await fill(); };
  for (let k = 59; k >= 45; k--) await off(k); out.oneByOne = [Object.keys(taken).length]; day(); await fill(); out.oneByOne.push(Object.keys(taken).length);
  await off(30); day(); await fill(); out.oneByOne.push(Object.keys(taken).length); await off(29); day(); await fill(); out.oneByOne.push(Object.keys(taken).length);
  await off(45); await off(43); day(); await fill(); out.oneByOne.push(Object.keys(taken).length);
  // nothing made to go for a song whose sound never came, or that can't fit even with every lower one gone
  reset(['a', 'b', 'c', 'd'], ['c', 'd']); store.kv.played = {a: 1}; est = () => ({usage: used(), quota: GB + 125 * MB});
  hooks.aac = () => { throw new TypeError('offline'); };
  await fill(); out.noSound = {kept: Object.keys(taken).sort(), cached: cache.size};
  reset(['a', 'b'], ['b']); store.kv.played = {a: 1}; est = null; sizes.set('a', 400 * MB);
  await fill(); out.tooBig = {kept: Object.keys(taken), gets: clone(gets), why: fillWhy};
  // the library said 10 MB, the sound was 40: its real size is kept, so the next saving doesn't fetch it again
  reset(['a', 'x'], ['x']); taken.x = 280 * MB; store.kv.taken = clone(taken); store.edits.push({f: 'x'}); est = null;
  sizes.set('a', 10 * MB); hooks.real = {a: 40 * MB};
  await fill(); await fill(); out.realSize = {kept: Object.keys(taken), aac: gets.aac, size: sizes.get('a') / MB, why: fillWhy};
  // two savings at once: one runs, the other joins it (each song fetched once)
  reset(['a', 'b', 'c']); est = null;
  await Promise.all([fill(), fill(), fill()]); out.together = {kept: Object.keys(taken).sort(), gets: clone(gets)};
  // Pause then Save again mid-way: the new saving waits for the old one to stop, never two at once
  reset(['a', 'b', 'c']); est = null; let again = null, most = 0; const going = new Set();
  hooks.pack = f => { if (f === 'a' && !again) { fillGen++; again = fill(); } };
  hooks.aac = f => { going.add(f); most = Math.max(most, going.size); };
  hooks.put = (s, k, v) => { if (k === 'taken') for (const f in v) going.delete(f); };
  await fill(); await again; out.paused = {kept: Object.keys(taken).sort(), gets: clone(gets), most};
  // the phone full while a song's being written down: it isn't counted as saved
  reset(['a']); est = null; let once = true;
  hooks.put = (s, k, v) => { if (k === 'taken' && once && 'a' in v) { once = false; const e = new Error('full'); e.name = 'QuotaExceededError'; throw e; } };
  await fill(); out.quota = {kept: Object.keys(taken), cached: cache.size, stored: Object.keys(store.kv.taken || {})};
  // the same when its version can't be written down, or any other write fails: the list and the sound files agree
  out.quotaV = [];
  for (const [key, name] of [['takenV', 'QuotaExceededError'], ['takenV', 'UnknownError'], ['taken', 'UnknownError']]) {
    reset(['a']); songs = [{f: 'a', v: '1'}]; est = null; let first = true;
    hooks.put = (s, k, v) => { if (k === key && first && (k !== 'taken' || 'a' in v)) { first = false; const e = new Error('no'); e.name = name; throw e; } };
    await fill(); out.quotaV.push({kept: Object.keys(taken), cached: cache.size, stored: Object.keys(store.kv.taken || {})});
  }
  // a song replaced at the same path: its old saved sound goes and the new one is saved
  reset(['a', 'b'], ['a', 'b']); est = () => ({usage: used(), quota: 50 * GB});
  songs = [{f: 'a', v: '1'}, {f: 'b', v: '1'}]; await renewed(); const first = clone(store.kv.takenV);
  songs = [{f: 'a', v: '2'}, {f: 'b', v: '1'}]; await renewed();
  const gone = {kept: Object.keys(taken).sort(), cached: cache.has(aacUrl('a'))};
  await fill(); out.replaced = {first, gone, after: Object.keys(taken).sort(), v: store.kv.takenV, aac: gets.aac};
  // ... and its waveform (the old recording's) is fetched again with it, its cues kept
  reset(['a', 'b'], ['a', 'b']); est = () => ({usage: used(), quota: 50 * GB});
  store.packs = {a: {f: 'a', wave: [9], cues: {pads: [7]}}, b: {f: 'b', wave: [8], cues: {}}};
  store.kv.packAt = {a: 1, b: 1};
  songs = [{f: 'a', v: '1'}, {f: 'b', v: '1'}]; await renewed();
  songs = [{f: 'a', v: '2'}, {f: 'b', v: '1'}]; await renewed();
  const dropped = {wave: store.packs.a.wave || null, cues: store.packs.a.cues, at: store.kv.packAt};
  await fill(); out.rewaved = {dropped, wave: store.packs.a.wave, b: store.packs.b.wave, packs: gets.pack};
  // a song listed with no version for now (the Mac couldn't read it): the one kept stays, so a replacement read later
  // still lets the old sound go
  reset(['a'], ['a']); songs = [{f: 'a', v: '1'}]; await renewed();
  songs = [{f: 'a'}]; await renewed(); const meanwhile = clone(store.kv.takenV);
  songs = [{f: 'a', v: '2'}]; await renewed();
  out.unread = {meanwhile, kept: Object.keys(taken), cached: cache.size};
  // versions kept before the sound's length and middle were in them (the same first 64 KB): taken, nothing goes; a
  // new first part (another sound) still lets the old one go
  reset(['a', 'b'], ['a', 'b']); store.kv.takenV = {a: '0123456789abcdef', b: '0123456789abcdef'};
  songs = [{f: 'a', v: '0123456789abcdef.0badf00d'}, {f: 'b', v: 'fedcba9876543210.0badf00d'}]; await renewed();
  out.longer = {kept: Object.keys(taken), v: store.kv.takenV, v2: store.kv.takenV2};
  // every page against every form the Mac has sent: no saved sound goes. The forms: v alone (before v2, and the
  // cloud), v and v2 (now), and v whole (a Mac between). The pages: the one before v2 and this one, in any order.
  const P = '0123456789abcdef', W = P + '.0badf00d';
  const forms = {short: {v: P}, both: {v: P, v2: W}, whole: {v: W}};
  out.compat = {};
  for (const order of [['new', 'old'], ['old', 'new'], ['new', 'new'], ['old', 'old']])
    for (const [a, fa] of Object.entries(forms)) for (const [b, fb] of Object.entries(forms)) {
      if (order[0] === 'old' && a === 'whole') continue;  // (no Mac sent v whole before this page)
      reset(['x', 'y'], ['x', 'y']); store.kv.takenV = {x: P, y: '123-456'};
      for (const [page, form] of [[order[0], fa], [order[1], fb]]) {
        songs = [{f: 'x', ...form}, {f: 'y', ...form}];
        if (page === 'old' && form.v2 === undefined && form.v === W) continue;  // (as above)
        await (page === 'old' ? oldRenewed() : renewed());
      }
      out.compat[order.join('>') + ' ' + a + '>' + b] = [Object.keys(taken).sort().join(''), cache.size];
    }
  // ... while a sound really replaced (the same first part, another length) still goes, once
  reset(['x'], ['x']); store.kv.takenV = {x: P}; songs = [{f: 'x', v: P, v2: W}]; await renewed();
  songs = [{f: 'x', v: P}]; await renewed();  // (a Mac back on the short form for a while: nothing goes)
  const kept = Object.keys(taken);
  songs = [{f: 'x', v: P, v2: P + '.feedface'}]; await renewed();
  out.longerReplaced = {kept, after: Object.keys(taken), cached: cache.size};
  // first saved from a Mac sending v whole (no v2): the whole kept, so another sound with the same intro still goes
  reset(['w']); est = () => ({usage: used(), quota: 50 * GB}); songs = [{f: 'w', v: W}];
  await fill(); const savedWhole = {kept: Object.keys(taken), v: store.kv.takenV, v2: store.kv.takenV2};
  songs = [{f: 'w', v: P + '.feedface'}]; await renewed();
  out.savedWhole = {...savedWhole, after: Object.keys(taken), cached: cache.size};
  // versions kept in the Mac's old form (size-mtime): taken as none yet, so no saved sound goes
  reset(['a', 'b'], ['a', 'b']); store.kv.takenV = {a: '4000000-1700000000', b: '5000-1'};
  songs = [{f: 'a', v: '0123456789abcdef'}, {f: 'b', v: 'fedcba9876543210'}]; await renewed();
  out.oldForm = {kept: Object.keys(taken).sort(), cached: cache.size, v: store.kv.takenV};
  // in the cloud, a chosen song with no sound up yet (no v) isn't asked for: no pack, no 404, nothing put off. It's
  // saved as soon as its sound is up; "X of Y" counts only the chosen songs, and how many are still on the Mac
  reset(['a', 'b', 'c']); HOME = 'the cloud'; choice = {lists: ['JL']}; est = () => ({usage: used(), quota: 50 * GB});
  songs = [{f: 'a', pl: 'JL', v: '1'}, {f: 'b', pl: 'JL'}, {f: 'c', v: '1'}, {f: 'd', pl: 'JL', big: 1}];
  await fill(); await storeLine();
  const before = {kept: Object.keys(taken), gets: clone(gets), text: els['#store'].textContent, coming, missed: store.kv.missed || {}};
  lined = 0; songs[1] = {f: 'b', pl: 'JL', v: '2'}; await fill(); await storeLine();
  out.cloudWait = {before, after: Object.keys(taken).sort(), text: els['#store'].textContent, coming, lined: lined > 0, take: els['#take'].hidden};
  // a song the cloud had no copy for (a 404) waits an hour, unless its version changed; one marked by an older page
  // (just the time) waits only while it has no version
  reset(['a']); HOME = 'the cloud'; choice = {all: true}; est = () => ({usage: used(), quota: 50 * GB}); songs = [{f: 'a', v: '1'}];
  hooks.status = () => 404; await fill(); const miss1 = gets.aac;
  await fill(); const miss2 = gets.aac;
  hooks.status = null; songs = [{f: 'a', v: '2'}]; await fill();
  const newV = {tries: [miss1, miss2, gets.aac], kept: Object.keys(taken)};
  reset(['a']); HOME = 'the cloud'; songs = [{f: 'a', v: '1'}]; store.kv.missed = {a: Date.now()}; await fill();
  out.missedV = {newV, oldMark: Object.keys(taken)};
  // the Mac's own page: every song is asked for (it makes the sound copy when asked), versions or not
  reset(['a', 'b']); HOME = 'the Mac'; choice = undefined; est = () => ({usage: used(), quota: 50 * GB});
  await fill(); out.macPage = Object.keys(taken).sort();
  // saving shows on the list (its marks, "On this phone") as soon as it's done
  reset(['a', 'b']); est = null; renders = 0; await fill(); out.shown = renders;
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "needs node")
class PhoneFill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("// ---- songs on this phone, saved by themselves")
        block = html[i:html.index("// ---- one song", i)]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "fill.js")
            with open(path, "w") as f:
                f.write(STUBS + block + OLD_PAGE + SCENARIOS)
            r = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_the_budget_is_a_share_of_the_quota_with_1_gb_always_left(self):
        a, b, c, blind = self.out["budget"]
        self.assertEqual(a["cap"], 5 * GB)           # half of what the browser gives
        self.assertEqual(b["cap"], 0.5 * GB)         # 1 GB of it always left
        self.assertEqual(c["cap"], 0)                # under 1 GB: nothing saved
        self.assertEqual(blind, {"used": 10 * MB, "cap": 300 * MB})  # (the browser won't say)

    def test_it_stops_at_the_floor(self):
        self.assertEqual(self.out["floor"]["kept"], ["a"])
        self.assertEqual(self.out["floor"]["why"], "full")

    def test_without_an_estimate_300_mb_at_most(self):
        b = self.out["blind"]
        self.assertEqual(b["kept"], 7)
        self.assertLessEqual(b["bytes"], 300 * MB)
        self.assertEqual(b["gets"], {"pack": 7, "aac": 7})  # one pack and one sound a song, none for songs not saved

    def test_the_librarys_sizes_plan_it_with_one_get_a_song(self):
        self.assertEqual(self.out["sized"]["kept"], ["a", "b", "c"])
        self.assertEqual(self.out["sized"]["bytes"], 290 * MB)
        self.assertEqual(self.out["sized"]["gets"], {"pack": 3, "aac": 3})
        self.assertEqual(self.out["sizedFull"]["kept"], ["a", "b"])  # c (70 MB) would pass 300 MB: never fetched
        self.assertEqual(self.out["sizedFull"]["gets"], {"pack": 2, "aac": 2})
        self.assertEqual(self.out["sizedFull"]["why"], "full")

    def test_nothing_goes_for_a_song_that_never_comes_or_never_fits(self):
        self.assertEqual(self.out["noSound"], {"kept": ["c", "d"], "cached": 2})
        self.assertEqual(self.out["tooBig"], {"kept": ["b"], "gets": {"pack": 0, "aac": 0}, "why": "full"})

    def test_a_sounds_real_size_is_kept_so_it_isnt_fetched_again(self):
        self.assertEqual(self.out["realSize"], {"kept": ["x"], "aac": 1, "size": 40, "why": "full"})

    def test_one_saving_at_a_time(self):
        self.assertEqual(self.out["together"], {"kept": ["a", "b", "c"], "gets": {"pack": 3, "aac": 3}})
        p = self.out["paused"]
        self.assertEqual((p["kept"], p["gets"], p["most"]), (["a", "b", "c"], {"pack": 3, "aac": 3}, 1))

    def test_a_song_not_written_down_is_not_counted_as_saved(self):
        self.assertEqual(self.out["quota"], {"kept": [], "cached": 0, "stored": []})
        for got in self.out["quotaV"]:  # (a line only with its sound, a sound only with its line)
            self.assertEqual(got, {"kept": [], "cached": 0, "stored": []})

    def test_a_song_replaced_at_the_same_path_is_saved_again(self):
        r = self.out["replaced"]
        self.assertEqual(r["first"], {"a": "1", "b": "1"})
        self.assertEqual(r["gone"], {"kept": ["b"], "cached": False})
        self.assertEqual(r["after"], ["a", "b"])
        self.assertEqual(r["v"], {"a": "2", "b": "1"})
        self.assertEqual(r["aac"], 1)

    def test_a_replaced_songs_waveform_is_fetched_again(self):
        self.assertEqual(self.out["rewaved"], {"dropped": {"wave": None, "cues": {"pads": [7]}, "at": {"b": 1}},
                                               "wave": [1], "b": [8], "packs": 1})

    def test_a_version_not_read_for_now_keeps_the_one_saved(self):
        self.assertEqual(self.out["unread"], {"meanwhile": {"a": "1"}, "kept": [], "cached": 0})

    def test_versions_kept_before_the_sounds_length_was_in_them_are_taken(self):
        self.assertEqual(self.out["longer"], {"kept": ["a"], "v": {"a": "0123456789abcdef"},
                                              "v2": {"a": "0123456789abcdef.0badf00d"}})

    def test_no_page_and_no_form_of_the_version_drops_a_saved_song(self):
        got = self.out["compat"]
        self.assertGreaterEqual(len(got), 30)
        for case, kept in got.items():
            self.assertEqual(kept, ["xy", 2], case)

    def test_a_sound_replaced_after_the_same_first_part_still_goes(self):
        self.assertEqual(self.out["longerReplaced"], {"kept": ["x"], "after": [], "cached": 0})

    def test_a_whole_version_sent_in_v_is_kept_when_saved(self):
        P = "0123456789abcdef"
        self.assertEqual(self.out["savedWhole"], {"kept": ["w"], "v": {"w": P}, "v2": {"w": P + ".0badf00d"},
                                                  "after": [], "cached": 0})

    def test_versions_in_the_macs_old_form_never_drop_a_saved_song(self):
        self.assertEqual(self.out["oldForm"], {"kept": ["a", "b"], "cached": 2,
                                               "v": {"a": "0123456789abcdef", "b": "fedcba9876543210"}})

    def test_in_safari_it_says_add_to_home_screen(self):
        self.assertEqual(self.out["safari"], "Add to Home Screen to keep songs offline.")

    def test_a_song_open_or_edited_mid_way_never_goes(self):
        self.assertEqual(self.out["free"]["kept"], ["a", "b", "c"])  # d (ranked last) made way for b
        self.assertEqual(self.out["pinned"]["kept"], ["a", "c", "d"])  # d opened, c edited: neither went, b waits
        self.assertEqual(self.out["pinned"]["why"], "full")
        self.assertEqual(self.out["pinned"]["cached"], 3)

    def test_a_browser_that_says_only_how_fast_asks_first(self):
        self.assertEqual(self.out["speedOnly"], {"kept": 0, "on": None})

    def test_make_room_lets_a_song_go(self):
        self.assertEqual(self.out["room"], {"made": True, "kept": ["a", "c"], "renders": 1})

    def test_the_list_shows_what_was_saved(self):
        self.assertEqual(self.out["shown"], 1)

    def test_songs_gone_from_the_library_never_empty_the_phone_in_one_go(self):
        self.assertEqual(self.out["goneToday"], 10)  # missing for less than a day: none yet
        self.assertEqual(self.out["goneFew"]["kept"], list("abcdefgh"))  # 2 of 10 gone since yesterday: their sound goes
        self.assertEqual(self.out["goneFew"]["cached"], 8)
        self.assertEqual(self.out["goneAll"], {"kept": list("abcdefghij"), "cached": 10})  # the list came back short: none
        self.assertEqual(self.out["goneThree"], 10)  # 3 of 10 (over a fifth): none
        self.assertEqual(self.out["goneEleven"], 60)  # 11 at once (over 10): none
        self.assertEqual(self.out["goneTen"], 50)  # 10 of 60: they go
        # 15 taken off one by one go a day later; 15 gone at once stay, and the next one alone still goes; back and off again: goes
        self.assertEqual(self.out["oneByOne"], [60, 45, 45, 44, 43])

    def test_not_now_is_kept_as_said(self):  # (the page's own store: a kept false stays false)
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            line = next(ln for ln in f if ln.startswith("const kv = "))
        js = ("const store = {fill: false, skew: 0};\nconst get = async (s, k) => store[k];\n" + line +
              "(async () => console.log(JSON.stringify([await kv('fill', null), await kv('skew', 5), await kv('none', 7)])))();")
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(r.stdout), [False, 0, 7], r.stderr)

    def test_a_song_the_cloud_wont_play_says_why(self):  # (the cloud resting or out of today's reads: its own words)
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("async function cloudWhy(")
        fn = html[i:html.index("\n}\n", i) + 3]
        self.assertIn("cloudWhy(A.src)", html)
        js = ("let answer;\nconst fetch = async (u, o) => answer(o);\n" + fn +
              "(async () => { const out = [];\n"
              "  answer = o => ({ok: false, json: async () => ({error: 'The cloud is resting until 1 Jan.'})}); out.push(await cloudWhy('/m/aac'));\n"
              "  answer = o => ({ok: true, json: async () => ({})}); out.push(await cloudWhy('/m/aac'));\n"
              "  answer = o => { throw new TypeError('offline'); }; out.push(await cloudWhy('/m/aac'));\n"
              "  answer = o => ({ok: false, json: async () => { throw new SyntaxError('html'); }}); out.push(await cloudWhy('/m/aac'));\n"
              "  console.log(JSON.stringify(out)); })();")
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(r.stdout), ["The cloud is resting until 1 Jan.", "", "", ""], r.stderr)

    def test_the_synced_playlist_is_saved_first_after_the_played_ones(self):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("let choice;")
        fn = html[i:html.index("\n}\n", html.index("async function ranks(", i)) + 3]
        js = ("const store = {played: {g: 2}};\nconst kv = async (k, d) => k in store ? store[k] : d;\n"
              "let songs = 'abcdefg'.split('').map(f => ({f, pl: 'ce'.includes(f) ? 'JL' : ''}));\n"
              "let imports = null, lists = [{name: 'All songs', files: ['a', 'b']}, {name: 'Newest', files: ['f', 'b']}, {name: 'JL', files: ['e', 'c']}];\n" + fn +
              "(async () => { const out = [[...(await ranks()).keys()]];\n"
              "  choice = {all: true}; out.push([...(await ranks()).keys()]);\n"
              "  choice = {lists: ['JL']}; out.push([...(await ranks()).keys()]);\n"  # (only the chosen songs: the played one not chosen too)
              "  choice = {lists: ['Newest', 'JL']}; out.push([...(await ranks()).entries()]);\n"
              "  console.log(JSON.stringify(out)); })();")
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(r.stdout), [list("gecfbad"), list("gecfbad"), list("ec"), [["e", 0], ["c", 1], ["f", 2], ["b", 3]]], r.stderr)

    def test_the_clouds_answer_stands_against_a_slow_read_of_the_kept_one(self):
        fn = self.page_part("let choice;", "// the songs chosen, by their playlists")
        out = self.node(r"""
let give; const kv = () => new Promise(r => { give = r; });
""" + fn + r"""
(async () => {
  const out = [];
  for (const [said, kept] of [[null, undefined], [{all: true}, null], [undefined, {lists: ['JL']}]]) {   // (the last: no word from the cloud, offline)
    choice = undefined; const asked = askedChoice(); choice = said; give(kept); out.push(await asked, choice); }
  console.log(JSON.stringify(out.map(c => c === undefined ? 'never asked' : c)));
})();""")
        self.assertEqual(out, [None, None, {"all": True}, {"all": True}, {"lists": ["JL"]}, {"lists": ["JL"]}])

    def test_which_songs_is_asked_once_and_saved_in_the_cloud(self):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('<b>Which songs on this phone?</b><button data-close aria-label="Close">', html)
        self.assertNotIn("$('#pick').oncancel", html)  # (Esc closes it, as every sheet)
        i = html.index("function pickNames(")
        fn = html[i:html.index("$('#joins').onclick", i)]
        js = (r"""
const els = {}, posted = [], kvs = {};
const mk = (sel, extra) => (els[sel] = els[sel] || Object.assign({hidden: false, open: false, checked: false, disabled: false, textContent: '', innerHTML: '',
  showModal() { this.open = true; shows++; }, close() { this.open = false; }}, extra || {}));
let shows = 0, boxes = [];
const $ = sel => mk(sel);
const document = {querySelectorAll: sel => sel === '#pick [name=pick]' ? [Object.assign($('#pick [value=all]'), {value: 'all'}), Object.assign($('#pick [value=lists]'), {value: 'lists'})]
  : sel.startsWith('#pickLists input') ? boxes.filter(b => !sel.endsWith(':checked') || b.checked) : [],
  querySelector: sel => sel === 'body.song' ? (inSong ? {} : null) : boxes.find(b => b.checked) || null};
let inSong = false;
const esc = s => String(s), put = async (st, v, k) => { kvs[k] = v; }, toast = () => {};
let songs = [{f: 'a', pl: 'JL 🐉'}, {f: 'b'}], lists = [{name: 'All songs'}, {name: 'House'}], imports = null, choice, me = null, filled = 0, counted = [], isOn = true, broke = false;
const loadLists = async () => {}, fill = () => { filled++; }, storeLine = () => { counted.push(choice); };
const api = async (p, b) => { if (broke) throw new Error('offline'); posted.push([p, b]); return {choice: b}; };
""" + fn + r"""
(async () => {
  const out = {};
  await pickAsk({name: 'Pat'}); out.old = [shows, choice === undefined];   // (a cloud that never asks)
  await pickAsk({name: 'Pat', choice: {all: true}}); out.chosen = [shows, kvs.choice];
  choice = undefined;
  const had = songs; songs = []; await pickAsk({name: 'Pat', choice: null}); out.empty = [shows, choice];   // (nothing sent yet: nothing to choose)
  songs = had; choice = undefined;
  await pickAsk({name: 'Pat', choice: null}); out.first = [shows, $('#pick').open, $('#pickSave').disabled, pickNames()];
  await pickAsk({name: 'Pat', choice: null}); out.again = shows;   // (already open: once)
  const names = () => $('#pickLists').innerHTML.match(/value="[^"]*"/g).length;
  lists.push({name: 'Techno'}); await pickDue(); out.more = names();   // (more playlists in, nothing ticked: drawn too)
  $('#pick [value=lists]').checked = true; boxes = [{value: 'JL 🐉', checked: true}, {value: 'House', checked: false}]; pickState();
  out.ready = $('#pickSave').disabled;
  lists.push({name: 'Garage'}); await pickDue(); out.ticked = names();   // (one ticked: left as it is)
  broke = true; await $('#pickSave').onclick(); out.failed = [$('#pick').open, $('#pickSave').disabled]; broke = false;
  $('#pick').close(); await pickDue(); out.closed = [shows, $('#pick').open];   // (closed: not again until the app opens next)
  await $('#macPick').onclick(); out.button = [shows, $('#pick').open]; $('#pick').close(); shows--;   // ("Choose your songs": the same question)
  $('#pick [value=lists]').checked = true;
  pickLoose = false; inSong = true; await pickDue(); out.inSong = shows; inSong = false;   // (never over a song being edited)
  await pickDue(); out.back = shows;
  await $('#pickSave').onclick();
  out.saved = [posted, choice, kvs.choice, $('#pick').open, filled, counted];
  choice = {lists: ['JL 🐉', 'Old name']}; await openPick(); out.missing = $('#pickLists').innerHTML;   // (renamed on the Mac)
  console.log(JSON.stringify(out));
})();""")
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        out = json.loads(r.stdout or "null")
        self.assertIsNotNone(out, r.stderr)
        self.assertEqual(out["old"], [0, True])
        self.assertEqual(out["chosen"], [0, {"all": True}])
        self.assertEqual(out["empty"], [0, None])
        self.assertEqual(out["first"], [1, True, True, ["JL 🐉", "House"]])
        self.assertEqual(out["again"], 1)
        self.assertEqual((out["more"], out["ticked"]), (3, 3))
        self.assertFalse(out["ready"])
        self.assertEqual(out["failed"], [True, False])
        self.assertEqual((out["closed"], out["inSong"], out["back"]), ([1, False], 1, 2))
        self.assertEqual(out["button"], [2, True])
        self.assertIn('value="JL 🐉" checked>', out["missing"])
        self.assertIn('<label class="dim"><input type="checkbox" value="Old name"> Old name (missing)</label>', out["missing"])
        self.assertEqual(out["saved"], [[["/api/account/songs", {"lists": ["JL 🐉"]}]], {"lists": ["JL 🐉"]}, {"lists": ["JL 🐉"]}, False, 1, [{"lists": ["JL 🐉"]}]])

    def page_part(self, start, end):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index(start)
        return html[i:html.index(end, i)]

    def node(self, js):
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        self.assertTrue(r.stdout, r.stderr)
        return json.loads(r.stdout)

    def test_lifting_the_finger_that_held_a_pad_never_presses_the_menu(self):
        fn = self.page_part("let menuTap = false;", "\n};\n") + "\n};\n"
        out = self.node(r"""
const els = {}, $ = s => els[s] = els[s] || {showModal() { this.open = true; }, close() { this.open = false; }};
const cur = {pads: [{s: 1, ms: 1000}, null], mem: []};
let menuAt = null, stopped = 0;
const picked = () => cur.pads[menuAt.pad], menuTitle = () => {}, menuTool = () => false, change = f => f();
""" + fn + r"""
const click = detail => $('#menu').onclick({detail, target: {dataset: {a: 'del'}}, preventDefault() { stopped++; }}), left = () => !!cur.pads[0];
menu({pad: 0}); click(1); const out = [[left(), $('#menu').open, stopped]];   // (held open, then lifted over Delete)
$('#menu').onpointerdown(); click(1); out.push([left(), $('#menu').open, stopped]);   // (a real tap on it)
cur.pads[0] = {s: 1, ms: 1000}; menu({pad: 0}); click(1); out.push([left(), stopped]);   // (opened again: again only a new tap)
click(0); out.push([left(), stopped]);   // (the keyboard, or VoiceOver)
console.log(JSON.stringify(out));""")
        self.assertEqual(out, [[True, True, 1], [False, False, 1], [True, 2], [False, 2]])

    def test_an_iphone_neither_selects_the_menus_words_nor_draws_emoji_arrows(self):
        css = self.page_part("<style>", "</style>")
        rule = css[css.index("  button, #menu {"):]
        self.assertIn("-webkit-user-select: none", rule[:rule.index("}")])
        self.assertIn("#menu input { user-select: text; -webkit-user-select: text; }", css)  # (Move to bar still takes typing)
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            self.assertNotRegex(f.read(), "[\u23ed\u23ee\u23ea\u23e9]")

    def test_the_first_view_is_needs_review_only_when_something_waits(self):
        fn = self.page_part("let firstView = '';", "\n}\n") + "\n}\n"
        i = fn.index("  const sel = $('#filter')")
        fn = fn[:fn.index("\n", i)] + "\n  return was;\n}\n"
        out = self.node(r"""
let songs = [], saved = null; const $ = () => ({value: ''}), needs = s => s.n, localStorage = {getItem: () => saved};
""" + fn + r"""
const out = [fillFilter()]; songs = [{n: 0}]; out.push(fillFilter()); songs = [{n: 1}]; out.push(fillFilter());   // (once shown it stays, whatever is saved later)
firstView = ''; out.push(fillFilter()); saved = 'l:House'; out.push(fillFilter());
console.log(JSON.stringify(out));""")
        self.assertEqual(out, ["review", "all", "all", "review", "l:House"])

    def test_the_usb_line_waits_for_a_saved_song(self):
        fn = self.page_part("const USBLINE", "\n") + "\n" + self.page_part("async function notes() {", "\n}\n") + "\n}\n"
        out = self.node(r"""
const box = {}, $ = () => box, kv = async (k, d) => d, esc = s => s, HOME = 'The Crate'; let taken = {};
""" + fn + r"""
(async () => { await notes(); const out = [box.innerHTML]; taken = {a: 5}; await notes(); out.push(box.innerHTML.includes(USBLINE)); console.log(JSON.stringify(out)); })();""")
        self.assertEqual(out, ["", True])

    def test_invite_a_friend_shares_the_front_page(self):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            self.assertEqual(f.read().count("<button data-invite type=\"button\">Invite a friend</button>"), 2)  # (your account, and Admin)
        out = self.node(r"""
const API = '', location = {href: 'https://crate.test/m/#a.aiff'}, setTimeout = () => 0, clearTimeout = () => {};
let shared = [], copied = [], asked = [];
const prompt = (m, l) => { asked.push(l); }, err = name => async () => { throw Object.assign(new Error('no'), {name}); };
""" + self.page_part("async function invite(b)", "for (const b of document").replace("navigator", "nav").replace("async function invite(b)", "async function invite(b, nav)") + r"""
(async () => {
  const clipboard = {writeText: async t => { copied.push(t); }}, share = async o => { shared.push(o.url); }, out = [];
  for (const nav of [{share, clipboard, maxTouchPoints: 5}, {share: err('AbortError'), clipboard, maxTouchPoints: 5}, {share: err('NotAllowedError'), clipboard, maxTouchPoints: 5},
    {share, clipboard, maxTouchPoints: 0}, {clipboard: {writeText: err('NotAllowedError')}, maxTouchPoints: 0}]) {
    const b = {textContent: 'Invite a friend'}; await invite(b, nav); out.push([b.textContent, shared.length, copied.length, asked.length]); }
  console.log(JSON.stringify([out, [...shared, ...copied, ...asked]]));
})();""")
        self.assertEqual(out[0], [["Invite a friend", 1, 0, 0], ["Invite a friend", 1, 0, 0], ["Copied", 1, 1, 0], ["Copied", 1, 2, 0], ["Invite a friend", 1, 2, 1]])
        self.assertEqual(set(out[1]), {"https://crate.test/"})

    def test_the_phone_says_the_mac_is_sending_or_to_open_it(self):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("let macBusy = ")
        fn = html[i:html.index("\n}\n", html.index("function macLine(", i)) + 3]
        js = ("const els = {};\nconst $ = id => (els[id] = els[id] || {});\nlet HOME = 'the cloud', songs = [], listAt = 0, fresh = 0, isOn = true, choice = {all: true};\n"
              "const freshList = async () => { fresh++; };\n" + fn +
              "const say = me => { macLine(me); return $('#macLine').hidden ? '' : $('#macLine').textContent; };\n"
              "const out = [say({mac: {n: 120, N: 2400, sending: true, ago: 5}}), say({mac: {n: 130, N: 2400, sending: true, ago: 5}}), fresh,\n"
              "  say({mac: {n: 130, N: 2400, sending: true, ago: 4000}}), say({mac: {n: 2400, N: 2400, sending: false, ago: 9000}}), say({mac: {n: 2400, N: 2400, sending: true, ago: 9000}}),\n"
              "  say({mac: null}), $('#macFirst').hidden, (songs = [{f: 'a'}], say({mac: null})), $('#macFirst').hidden, say({}), (HOME = 'the Mac', say({mac: {n: 1, N: 2, sending: true, ago: 1}}))];\n"
              # (chosen songs with no sound in the cloud yet: how many, and to keep the Mac on, or open it, with a "?")
              "HOME = 'the cloud'; coming = 57;\n"
              "out.push(say({mac: {n: 224, N: 224, sending: false, ago: 30}}), macBusy, $('#macWhy').hidden, say({mac: {n: 55, N: 224, sending: true, ago: 4000}}),\n"
              "  (macLine(), $('#macLine').textContent), say({mac: null}), (coming = 1, say({mac: {n: 1, N: 2, sending: true, ago: 4000}})), (coming = 0, say({mac: {n: 224, N: 224, sending: false, ago: 30}})), $('#macWhy').hidden);\n"
              # ("Which songs?" closed unanswered: the Mac sends no sound, so nothing is said to be coming, and one button asks)
              "const ask = () => [$('#macLine').hidden ? '' : $('#macLine').textContent, $('#macPick').hidden, $('#macWhy').hidden];\n"
              "coming = 300; choice = null;\n"
              "for (const mac of [{n: 0, N: 0, sending: true, ago: 5}, {n: 0, N: 0, sending: false, ago: 5}, {n: 0, N: 0, sending: true, ago: 4000}, {n: 0, N: 0, sending: false, ago: 4000}]) { macLine({mac}); out.push(ask()); }\n"
              "choice = {all: true}; macLine(); out.push(ask()); choice = null; songs = []; macLine(); out.push($('#macPick').hidden);\n"
              "console.log(JSON.stringify(out));")
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(r.stdout), [
            "Your Mac is sending your songs: 120 of 2,400", "Your Mac is sending your songs: 130 of 2,400", 2,  # (none on the page yet: the list at the first word)
            "Open The Crate on your Mac to send your songs", "", "",  # (all up: the phone works with the Mac off)
            "", False, "", True, "", "",  # (no Mac and no songs yet: the Download for Mac card, not the line)
            "57 still coming from your Mac — keep the Mac on", True, False, "57 songs wait on your Mac: open The Crate there",
            "57 songs wait on your Mac: open The Crate there", "57 songs wait on your Mac: open The Crate there", "1 song waits on your Mac: open The Crate there", "", True,
            ["Your Mac is sending your songs", False, True], ["", False, True], ["", False, True], ["", False, True],
            ["300 songs wait on your Mac: open The Crate there", True, False], True], r.stderr)

    def test_the_first_songs_and_the_last_ones_reach_a_page_left_open(self):
        """Signed in on the phone first, the Mac set up after: the list comes as the Mac sends it, all of it, whether
        the page stays open or is come back to. Before "Which songs?" is answered the Mac counts none (0 of 0)."""
        fn = (self.page_part("let macBusy = false", '// "Which songs on this phone?"') + self.page_part("let listTry = 0;", "// the cloud: this month's cost")
              + self.page_part("const rebell =", "\n"))
        out = self.node(r"""
const wait = () => new Promise(r => setTimeout(r, 5)), real = Date.now; let t = real(); Date.now = () => t;
const page = new Function('E', `const els = {}, $ = s => els[s] = els[s] || {}; let songs = [], choice = null, listAt = 0, HOME = 'the cloud', isOn = true;
  const put = async () => {}, bell = () => {}, pickDue = () => { E.asked = true; }, loadLists = async () => {}, takeSongs = async d => { songs = d.songs; macLine(); };  // (drawn again, as the page does)
  const api = async p => { E.calls.push(p); if (E.broke || (E.noList && p !== '/api/me')) throw new Error('offline'); return p === '/api/me' ? E.me : {songs: E.songs}; };
  """ + fn.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${") + r"""
  return {first: () => macLine(E.me), rebell, macCheck, line: () => els['#macLine'].hidden ? '' : els['#macLine'].textContent, n: () => songs.length};`);
const cloud = (n, N, up, sending, ago = 5) => ({songs: Array(up).fill({f: 'a'}), me: {mac: {n, N, sending, ago}, choice: null}});
const start = async () => { const E = {calls: [], songs: [], me: {mac: null, choice: null}}, p = page(E); p.first(); await wait(); return [E, p]; };
(async () => {
  const out = {};
  for (const [k, counts] of [['counted', n => [n, 300]], ['uncounted', () => [0, 0]]]) {
    let [E, p] = await start(); out[k] = [];
    for (const [up, sending] of [[0, true], [20, true], [200, true], [300, false], [300, false]]) {
      t += 61e3; E.calls.length = 0; Object.assign(E, cloud(...counts(up), up, sending)); await p.macCheck(); await wait(); out[k].push([p.n(), p.line(), E.calls.length]); }
    [E, p] = await start(); Object.assign(E, cloud(...counts(300), 300, false, 60)); await p.rebell(); await wait(); out[k + 'Back'] = [p.n(), E.asked];
  }
  let [E, p] = await start(); Object.assign(E, cloud(0, 0, 300, false), {broke: true}); t += 61e3; await p.macCheck(); await wait();
  E.broke = false; t += 61e3; await p.macCheck(); await wait(); out.offline = p.n();   // (no signal for a minute: asked again)
  // (the last list fails once: the next minute has all of it, as does a page left and come back to; then no more is asked)
  for (const [k, again] of [['failed', p => { t += 61e3; return p.macCheck(); }], ['failedBack', p => p.rebell()]]) {
    [E, p] = await start(); for (const up of [20, 200]) { Object.assign(E, cloud(0, 0, up, true)); t += 61e3; await p.macCheck(); await wait(); }
    Object.assign(E, cloud(0, 0, 300, false), {noList: true}); t += 61e3; await p.macCheck(); await wait(); out[k] = [p.n()];
    E.noList = false; await again(p); await wait(); out[k].push(p.n()); E.calls.length = 0; t += 61e3; await p.macCheck(); await wait(); out[k].push(E.calls.length); }
  [E, p] = await start(); Object.assign(E, cloud(0, 0, 20, true, 4000)); t += 61e3; await p.macCheck(); await wait(); out.shut = [p.line(), p.n()];
  E.calls.length = 0; t += 61e3; await p.macCheck(); await wait(); out.shut.push(E.calls.join());   // (the Mac shut halfway: only asked about, the list not fetched again)
  console.log(JSON.stringify(out));
})();""")
        said = "Your Mac is sending your songs"
        self.assertEqual(out["counted"], [[0, said + ": 0 of 300", 2], [20, said + ": 20 of 300", 2], [200, said + ": 200 of 300", 2], [300, "", 2], [300, "", 0]])
        self.assertEqual(out["uncounted"], [[0, said, 2], [20, said, 2], [200, said, 2], [300, "", 2], [300, "", 0]])
        self.assertEqual((out["countedBack"], out["uncountedBack"]), ([300, True], [300, True]))
        self.assertEqual((out["failed"], out["failedBack"]), ([200, 300, 0], [200, 300, 0]))
        self.assertEqual((out["offline"], out["shut"]), (300, ["", 20, "/api/me"]))  # (its songs not chosen yet: the button, not this line)

    def test_songs_still_on_the_mac_are_waited_for_not_tried(self):
        w = self.out["cloudWait"]
        self.assertEqual(w["before"]["kept"], ["a"])
        self.assertEqual(w["before"]["gets"], {"pack": 1, "aac": 1})  # (b: nothing asked; c: not chosen)
        self.assertEqual(w["before"]["text"], "1 of 2 songs on this phone")  # (d: too big for the cloud, never here)
        self.assertEqual(w["before"]["coming"], 1)  # (d: too big for the cloud, not waited for)
        self.assertEqual(w["before"]["missed"], {})
        self.assertEqual(w["after"], ["a", "b"])  # (its sound up: saved at once, not an hour later)
        self.assertEqual(w["text"], "2 of 2 songs on this phone")
        self.assertEqual(w["coming"], 0)
        self.assertTrue(w["lined"])
        self.assertTrue(w["take"])

    def test_a_missing_copy_is_tried_again_once_its_version_changes(self):
        m = self.out["missedV"]
        self.assertEqual(m["newV"]["tries"], [1, 1, 2])
        self.assertEqual(m["newV"]["kept"], ["a"])
        self.assertEqual(m["oldMark"], ["a"])
        self.assertEqual(self.out["macPage"], ["a", "b"])

    def test_an_iphone_is_asked_once(self):
        ask = self.out["ask"]
        self.assertEqual(ask["kept"], 0)
        self.assertRegex(ask["text"], r"^Save your songs to this phone\? About [\d.]+ GB\.$")
        self.assertFalse(ask["later"])
        self.assertEqual(ask["btn"], "Save")
        saved = self.out["saved"]
        self.assertEqual(saved["kept"], 2)
        self.assertEqual(saved["text"], "2 of 2 songs on this phone")
        self.assertTrue(saved["later"])
        no = self.out["notNow"]
        self.assertEqual((no["kept"], no["asked"], no["btn"], no["later"]), (0, False, "Save", True))


# No song's sound is fetched twice. Each case: the page as it was (songs saved), what changed, then the page opened again.
TWICE = r"""
const fs = require('fs');
const reopen = async list => { songs = list; await renewed(); await fill(); };  // (a page load: takeSongs, then fill)
const P = '0123456789abcdef', V = n => P.slice(0, 15) + n, W = (n, x = '0badf00d') => V(n) + '.' + x;
const mac = (f, n, o = {}) => ({f, v: V(n), v2: W(n), ...o}), cloud = (f, n, o = {}) => ({f, v: n + 'aac456789abcdef', v2: W(n), ...o});
const at = () => Object.keys(taken).sort();
const bytes = async f => { const r = cache.get(aacUrl(f)); return r ? (await r.clone().blob()).size : 0; };
const start = async (list, home = 'the Mac', who = '') => { reset([]); movedFor = null; HOME = home; acct = who; choice = undefined; lists = null; SIZE = 1000;
  est = () => ({usage: used(), quota: 50 * 1024 ** 3}); await reopen(list); gets = {pack: 0, aac: 0}; };
(async () => {
  const out = {};
  for (const [home, song, who] of [['the Mac', mac, ''], ['the cloud', cloud, 'u1']]) {
    const o = out[home] = {};
    // an update: a new worker with a bumped SHELL takes over (only its own old copy of the page goes), the page loads again
    await start([song('a', 1), song('b', 2)], home, who);
    const boxes = new Map([['crate-audio', cache], ['crate-shell-v3', new Map()]]), on = {}; let waits = [];
    const box = k => { if (!boxes.has(k)) boxes.set(k, new Map()); const m = boxes.get(k); return {addAll: async fs => fs.forEach(f => m.set(f, 1)), put: async (u, r) => m.set(u, r)}; };
    new Function('self', 'caches', 'location', fs.readFileSync(process.argv[process.argv.length - 1], 'utf8').replace('crate-shell-v3', 'crate-shell-v99'))(
      {addEventListener: (k, f) => { on[k] = f; }, skipWaiting: async () => {}, clients: {claim: async () => {}}},
      {open: async k => box(k), keys: async () => [...boxes.keys()], delete: async k => boxes.delete(k)}, {origin: 'http://x'});
    for (const k of ['install', 'activate']) { on[k]({waitUntil: p => waits.push(p)}); await Promise.all(waits); }
    songs = []; taken = clone(store.kv.taken); await reopen([song('a', 1), song('b', 2)]);
    o.update = {boxes: [...boxes.keys()].sort(), kept: at(), aac: gets.aac, same: boxes.get('crate-audio') === cache && cache.size};
    // in two playlists (and the synced one): saved once
    await start([], home, who); lists = [{name: 'One', files: ['a']}, {name: 'Two', files: ['a']}];
    await reopen([song('a', 1, {pl: 'JL', lists: ['One', 'Two']})]); await fill(); o.two = {kept: at(), aac: gets.aac};
    lists = null;
    // the app closed between the sound and its line in the list: used as it is, whole; a sound that isn't this recording's
    // any more, or has no id with it, or was cut short, is fetched
    await start([song('a', 1)], home, who); delete taken.a; await put('kv', taken, 'taken'); await reopen([song('a', 1)]);
    o.killed = {kept: at(), aac: gets.aac, size: await bytes('a'), stored: Object.keys(store.kv.taken)};
    delete taken.a; await reopen([song('a', 7)]); o.killedOld = {kept: at(), aac: gets.aac, id: cache.get(aacUrl('a')).headers.get('X-Crate-Id') === soundId(songs[0])};
    await start([song('a', 1)], home, who); delete taken.a; cache.set(aacUrl('a'), new Response(new Uint8Array(1000))); await reopen([song('a', 1)]); o.killedNoId = gets.aac;
    await start([song('a', 1)], home, who); delete taken.a; { const h = new Headers(cache.get(aacUrl('a')).headers); cache.set(aacUrl('a'), new Response(new Uint8Array(400), {headers: h})); }
    await reopen([song('a', 1)]); o.killedShort = {aac: gets.aac, size: await bytes('a')};
    // renamed, or moved to another genre folder: the sound, the cues and the waveform, its place in line go along
    await start([song('House/a', 1), song('b', 2)], home, who); store.kv.played = {'House/a': 5}; store.packs['House/a'] = {f: 'House/a', wave: [9], cues: {pads: [7]}};
    await reopen([song('Techno/a', 1), song('b', 2)]);
    o.renamed = {kept: at(), aac: gets.aac, pack: gets.pack, cues: store.packs['Techno/a'], played: store.kv.played, size: await bytes('Techno/a'), old: cache.has(aacUrl('House/a')), stale: store.kv.packAt};
    await reopen([song('Techno/a', 1), song('b', 2)]); o.renamedAgain = gets.aac;
    // ... an edit waiting on the old name: nothing of the old one goes
    await start([song('a', 1)], home, who); store.edits = [{f: 'a'}]; await reopen([song('z', 1)]); o.renamedEdit = {kept: at(), aac: gets.aac, edits: store.edits.length};
    // ... while saving is paused, or with no signal: still moved, so it plays
    await start([song('a', 1)], home, who); store.kv.fill = false; isOn = false; await reopen([song('z', 1)]); o.renamedOff = {kept: at(), aac: gets.aac}; isOn = true;
    // ... another recording under the new name: fetched
    await start([song('a', 1)], home, who); await reopen([song('z', 3)]); o.other = {aac: gets.aac, has: 'z' in taken};
    // the same recording at two paths: the second is copied on the phone
    await start([song('a', 1)], home, who); await reopen([song('a', 1), song('a copy', 1)]); o.twin = {kept: at(), aac: gets.aac};
    // replaced at the same path: fetched again, once
    await start([song('a', 1)], home, who); await reopen([song('a', 4)]); await fill(); o.replaced = {kept: at(), aac: gets.aac};
    // signed out and in again: the list is empty meanwhile, then the same
    await start([song('a', 1), song('b', 2)], home, who); await reopen([]); taken = clone(store.kv.taken); await reopen([song('a', 1), song('b', 2)]); o.again = {kept: at(), aac: gets.aac};
    // ... the playlists not read yet when it starts: the songs chosen by them stay
    await start([song('a', 1), song('b', 2)], home, who); choice = {lists: ['Set']}; await reopen([song('a', 1), song('b', 2)]);
    lists = [{name: 'Set', files: ['a', 'b']}]; await fill(); o.lateLists = {kept: at(), aac: gets.aac}; lists = null;
    // a newer page about to load: saving stops between two songs, and the rest is saved after, each once
    await start([], home, who); let n = 0; hooks.aac = () => { n++; }; makeWay = () => n >= 2; await reopen([1, 2, 3, 4].map(i => song('s' + i, i)));
    const first = at().length; makeWay = () => false; taken = clone(store.kv.taken); await reopen([1, 2, 3, 4].map(i => song('s' + i, i))); o.midway = {first, kept: at().length, aac: gets.aac};
  }
  // the Mac: two songs that only start the same are two recordings, and one listed in the old short form has no id
  await start([{f: 'a', v: V(1), v2: W(1)}]); await reopen([{f: 'z', v: V(1), v2: W(1, 'feedface')}]); out.sameStart = gets.aac;
  await start([{f: 'a', v: V(1)}]); await reopen([{f: 'z', v: V(1)}]); out.shortForm = gets.aac;
  // the cloud: the Mac's id ahead of the sound that's up (an upload still to come) moves nothing by itself
  await start([cloud('a', 1)], 'the cloud', 'u1'); await reopen([{f: 'z', v: 'f'.repeat(16), v2: W(1)}]); out.stale = gets.aac;
  // another account on this phone: none of the first one's sounds or cues are used for it, and none of them go for it
  await start([cloud('a', 1), cloud('b', 2)], 'the cloud', 'u1'); store.packs.a = {f: 'a', wave: [9], cues: {pads: ['theirs']}}; cache.set(aacUrl('q'), cache.get(aacUrl('b')).clone());
  acct = 'u2'; store.kv.goneAt = {a: 1, b: 1}; await reopen([cloud('mine', 1), cloud('q', 2)]);
  out.stranger = {aac: gets.aac, kept: at(), cues: (store.packs.mine || {}).cues || null, by: store.kv.takenBy};
  acct = 'u1'; gets.aac = 0; await reopen([cloud('a', 1), cloud('b', 2)]); out.back = {aac: gets.aac, has: ['a', 'b'].every(f => f in taken)};
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "needs node")
class NothingTwice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "m.html"), encoding="utf-8") as f:
            html = f.read()
        i = html.index("// ---- songs on this phone, saved by themselves")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "twice.js")
            with open(path, "w") as f:
                f.write(STUBS + html[i:html.index("// ---- one song", i)] + TWICE)
            r = subprocess.run([NODE, path, os.path.join(HERE, "sw.js")], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def each(self, key):
        for home in ("the Mac", "the cloud"):
            with self.subTest(home):
                yield self.out[home][key]

    def test_an_update_fetches_no_saved_song_again(self):
        for o in self.each("update"):
            self.assertEqual(o, {"boxes": ["crate-audio", "crate-shell-v99"], "kept": ["a", "b"], "aac": 0, "same": 2})
        for o in self.each("midway"):  # (stopped for the new page between two songs: each one still once)
            self.assertEqual(o, {"first": 2, "kept": 4, "aac": 4})

    def test_a_song_in_two_playlists_is_fetched_once(self):
        for o in self.each("two"):
            self.assertEqual(o, {"kept": ["a"], "aac": 1})

    def test_the_app_closed_halfway_uses_the_sound_it_has(self):
        for o in self.each("killed"):
            self.assertEqual(o, {"kept": ["a"], "aac": 0, "size": 1000, "stored": ["a"]})
        for o in self.each("killedOld"):  # (replaced since: the new one, never the old sound under the new version)
            self.assertEqual(o, {"kept": ["a"], "aac": 1, "id": True})
        for o in self.each("killedNoId"):
            self.assertEqual(o, 1)
        for o in self.each("killedShort"):
            self.assertEqual(o, {"aac": 1, "size": 1000})

    def test_a_renamed_or_moved_file_keeps_its_sound_and_cues(self):
        for o in self.each("renamed"):
            self.assertEqual((o["kept"], o["aac"], o["pack"], o["size"], o["old"]), (["Techno/a", "b"], 0, 0, 1000, False))
            self.assertEqual(o["cues"], {"f": "Techno/a", "wave": [9], "cues": {"pads": [7]}})
            self.assertEqual((o["played"], o["stale"]), ({"Techno/a": 5}, {"Techno/a": 1}))  # its cues are read again, soon
        for o in self.each("renamedAgain"):
            self.assertEqual(o, 0)
        for o in self.each("renamedEdit"):
            self.assertEqual(o, {"kept": ["a", "z"], "aac": 0, "edits": 1})
        for o in self.each("renamedOff"):
            self.assertEqual(o, {"kept": ["z"], "aac": 0})
        for o in self.each("twin"):
            self.assertEqual(o, {"kept": ["a", "a copy"], "aac": 0})

    def test_another_recording_is_always_fetched(self):
        for o in self.each("other"):
            self.assertEqual(o, {"aac": 1, "has": True})
        for o in self.each("replaced"):
            self.assertEqual(o, {"kept": ["a"], "aac": 1})
        self.assertEqual((self.out["sameStart"], self.out["shortForm"], self.out["stale"]), (1, 1, 1))

    def test_signed_out_and_in_again_fetches_nothing(self):
        for key in ("again", "lateLists"):
            for o in self.each(key):
                self.assertEqual(o, {"kept": ["a", "b"], "aac": 0})

    def test_another_account_gets_none_of_the_first_ones(self):
        o = self.out["stranger"]
        self.assertEqual((o["aac"], o["cues"]), (2, None))
        self.assertEqual(o["kept"], ["a", "b", "mine", "q"])  # (the first one's stay for its return)
        self.assertEqual(o["by"], {"a": "u1", "b": "u1", "mine": "u2", "q": "u2"})
        self.assertEqual(self.out["back"], {"aac": 0, "has": True})


if __name__ == "__main__":
    unittest.main()
