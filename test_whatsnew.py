"""After an update: "The Crate updated" once per version, with What's new listing only the lines added since
(whatsnew.py, whatsnew.json, the notice in alive.js). Temp folders only:

    python3 -m unittest test_whatsnew
"""
import json, os, shutil, subprocess, tempfile, time, unittest
from unittest import mock

import whatsnew

HERE = os.path.dirname(os.path.abspath(__file__))


class TheFile(unittest.TestCase):
    def test_whatsnew_json_parses(self):
        lines = whatsnew.notes(HERE)  # (raises on a file that doesn't parse)
        self.assertTrue(lines)
        self.assertEqual(len(lines), len(set(lines)), "a line twice")
        for t in lines:
            self.assertNotIn("\n", t)
            self.assertLessEqual(len(t), 140, f"one short line each: {t!r}")


class Seen(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def write(self, notes):
        with open(os.path.join(self.d, whatsnew.NOTES), "w") as f:
            json.dump(notes, f)

    def state(self, v):
        return whatsnew.state(self.d, self.d, v)

    def test_a_fresh_install_says_nothing_then_lists_only_what_came_since(self):
        self.write({"2026-12-01": ["Old thing"]})
        self.assertFalse(self.state("aaa")["updated"])
        self.write({"2026-12-01": ["Old thing"], "2026-12-19": ["New A", "New B"]})
        s = self.state("bbb")
        self.assertEqual(s, {"updated": True, "version": "bbb", "notes": ["New A", "New B"]})
        self.assertEqual(self.state("bbb"), s, "until it's seen, every page open shows it")
        self.assertTrue(whatsnew.mark(self.d, self.d, "bbb"))
        self.assertFalse(self.state("bbb")["updated"], "once per version")
        self.assertFalse(whatsnew.mark(self.d, self.d, "bbb"))

    def test_missed_updates_list_everything_since_the_last_one_seen(self):
        self.write({"2026-12-01": ["One"]})
        self.state("v1")
        self.write({"2026-12-01": ["One"], "2026-12-02": ["Two"]})
        self.state("v2")  # (never seen: the page wasn't opened)
        self.write({"2026-12-01": ["One"], "2026-12-02": ["Two"], "2026-12-03": ["Three"]})
        self.assertEqual(self.state("v3")["notes"], ["Three", "Two"], "newest first")

    def test_a_small_fix_just_says_updated(self):
        self.write({"2026-12-01": ["One"]})
        self.state("v1")
        self.assertEqual(self.state("v2"), {"updated": True, "version": "v2", "notes": []})

    def test_a_copy_that_updated_before_this_existed_hears_it_all_once(self):
        open(os.path.join(self.d, ".app-updated"), "w").close()  # (update.sh leaves it)
        self.write({"2026-12-19": ["New A"]})
        self.assertEqual(self.state("v1")["notes"], ["New A"])
        whatsnew.mark(self.d, self.d, "v1")
        self.assertFalse(self.state("v1")["updated"])

    def test_a_broken_file_still_says_updated_and_never_breaks_the_page(self):
        self.write({"2026-12-01": ["One"]})
        self.state("v1")
        with open(os.path.join(self.d, whatsnew.NOTES), "w") as f:
            f.write("{not json")
        self.assertEqual(self.state("v2")["notes"], [])
        for bad in ({"Dec 19": ["x"]}, {"2026-12-19": []}, {"2026-12-19": [""]}, ["x"]):
            self.write(bad)
            with self.assertRaises(ValueError):
                whatsnew.notes(self.d)

    def test_a_longer_short_commit_id_is_no_update(self):
        self.write({"2026-12-01": ["One"]})
        self.state("a1b2c3d")
        self.assertFalse(self.state("a1b2c3d4")["updated"], "git grew the id by a letter: same commit")
        self.assertTrue(self.state("a1b2c3e")["updated"])

    def test_no_version_no_notice(self):
        self.write({"2026-12-01": ["One"]})
        self.assertFalse(self.state("")["updated"])
        self.assertFalse(os.path.exists(os.path.join(self.d, whatsnew.SEEN)))


class Server(unittest.TestCase):
    def test_the_page_asks_and_marks_through_the_app(self):
        import app
        from test_startup import Server as Srv
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        shutil.copy(os.path.join(HERE, whatsnew.NOTES), d)
        with open(os.path.join(d, whatsnew.SEEN), "w") as f:  # the version it had, before any of today's lines
            json.dump({"version": "old", "seen": []}, f)
        with Srv() as s, mock.patch.object(app, "DIR", d), mock.patch.object(app, "VERSION", "new"):
            s.go.set()
            for _ in range(50):
                if app._ready.is_set():
                    break
                time.sleep(0.05)
            j = json.loads(s.get("/api/whatsnew")[3])
            self.assertTrue(j["updated"])
            self.assertEqual(j["notes"], whatsnew.notes(HERE)[:whatsnew.MOST])
            s.post("/api/whatsnew", {"version": "stale"})  # a page left open from before can't mark it
            self.assertTrue(json.loads(s.get("/api/whatsnew")[3])["updated"])
            s.post("/api/whatsnew", {"version": "new"})
            self.assertFalse(json.loads(s.get("/api/whatsnew")[3])["updated"])


def git(d, *a):
    return subprocess.run(["git", "-C", d, *a], capture_output=True, text=True, check=True).stdout.strip()


class UpdateButton(unittest.TestCase):
    """Update shows only when The Crate's GitHub has something this copy lacks: a copy's own commits don't count."""
    def behind(self, copy, hub):
        import app
        upd = {"at": 0.0, "behind": -1, "busy": False}
        with mock.patch.object(app, "DIR", copy), mock.patch.object(app, "_upd", upd), \
             mock.patch.dict(app.EDITION, {"app": False}), mock.patch.dict(os.environ, {"CRATE_UPSTREAM": hub}):
            app.update_check()
            for _ in range(200):
                if not upd["busy"]:
                    break
                time.sleep(0.05)
        return upd["behind"]

    def test_a_copy_with_its_own_commits_counts_only_whats_new(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        hub, work, copy = (os.path.join(tmp, n) for n in ("hub.git", "work", "copy"))
        with mock.patch.dict(os.environ, env):
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", hub], check=True)
            subprocess.run(["git", "clone", "-q", hub, work], check=True, capture_output=True)
            open(os.path.join(work, "a"), "w").close()
            git(work, "add", "-A"), git(work, "commit", "-qm", "a"), git(work, "push", "-q", "origin", "main")
            subprocess.run(["git", "clone", "-q", hub, copy], check=True, capture_output=True)
            open(os.path.join(copy, "mine"), "w").close()  # the copy's own commit
            git(copy, "add", "-A"), git(copy, "commit", "-qm", "mine")
            self.assertEqual(self.behind(copy, hub), 0)  # nothing new: no Update
            open(os.path.join(work, "b"), "w").close()  # a new version on GitHub
            git(work, "add", "-A"), git(work, "commit", "-qm", "b"), git(work, "push", "-q", "origin", "main")
            self.assertEqual(self.behind(copy, hub), 1)


NODE = r"""
const assert = require('assert');
const fs = require('fs');
let els = {}, on = {}, posts = [], answer = {}, intervals = [];
const el = tag => ({ tag, children: [], attrs: {}, style: {}, classList: { add() {}, remove() {}, contains: () => false }, parent: null,
  append(...c) { this.children.push(...c); c.forEach(x => { x.parent = this; if (x.id) els[x.id] = x; }); },
  setAttribute(k, v) { this.attrs[k] = v; },
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(x => x !== this); if (els[this.id] === this) delete els[this.id]; } });
const tick = () => new Promise(r => setImmediate(r));
const run = async (a, extra) => {
  els = Object.assign({}, extra || {}); on = {}; posts = []; answer = a; intervals = [];
  globalThis.document = { createElement: el, getElementById: id => els[id] || null, head: el('head'), body: el('body'),
    documentElement: el('html'), visibilityState: 'visible', querySelector: q => q === 'meta[name="crate-loading"]' ? {} : null,
    addEventListener(ev, f) { (on[ev] = on[ev] || []).push(f); } };
  globalThis.location = { href: 'http://localhost:4780/', origin: 'http://localhost:4780', hostname: 'localhost', reload() {} };
  globalThis.setTimeout = () => 0; globalThis.clearTimeout = () => {};
  globalThis.setInterval = f => { intervals.push(f); return intervals.length; };
  globalThis.clearInterval = n => { intervals[n - 1] = () => {}; };
  globalThis.fetch = async (url, init) => {
    if (url === '/api/whatsnew' && init && init.method === 'POST') posts.push(JSON.parse(init.body));
    return { ok: true, headers: { get: () => null }, json: async () => url === '/api/whatsnew' ? answer : {} };
  };
  globalThis.window = globalThis;
  eval(fs.readFileSync(process.argv[process.argv.length - 1], 'utf8'));
  await crateLoading.until(Promise.resolve());
  for (let i = 0; i < 5; i++) await tick();
};
const find = (n, cls) => n.className === cls ? n : (n.children || []).map(c => find(c, cls)).find(Boolean);
(async () => {
  await run({ updated: false });
  assert.strictEqual(els.crateNew, undefined, 'no update: nothing');

  await run({ updated: true, version: 'v2', notes: [] });
  const box = els.crateNew;
  assert.strictEqual(find(box, 'cnText').textContent, 'The Crate updated');
  assert.strictEqual(find(box, 'cnMore'), undefined, "a small fix: no What's new");
  find(box, 'cnX').onclick();
  assert.strictEqual(els.crateNew, undefined, 'the gray x closes it');
  assert.deepStrictEqual(posts, [{ version: 'v2' }], 'and it is seen');

  await run({ updated: true, version: 'v3', notes: ['New A', 'New B'] });
  const more = find(els.crateNew, 'cnMore'), list = els.crateNewList;
  assert.strictEqual(more.textContent, "What's new");
  assert.ok(list.hidden, 'the list behind one click');
  assert.deepStrictEqual(list.children.map(li => li.textContent), ['New A', 'New B']);
  more.onclick();
  assert.ok(!list.hidden && more.attrs['aria-expanded'] === 'true');
  assert.deepStrictEqual(posts, [{ version: 'v3' }]);

  await run({ updated: true, version: 'v4', notes: [] });  // left on screen: seen after 4 s in view
  for (let i = 0; i < 6; i++) intervals.forEach(f => f());
  assert.deepStrictEqual(posts, [], 'no one at the Mac (a reload after the daily update): never seen unread');
  on.pointermove.forEach(f => f());
  document.visibilityState = 'hidden';
  for (let i = 0; i < 6; i++) intervals.forEach(f => f());
  assert.deepStrictEqual(posts, [], 'a background tab never counts');
  document.visibilityState = 'visible';
  for (let i = 0; i < 3; i++) intervals.forEach(f => f());
  assert.deepStrictEqual(posts, []);
  intervals.forEach(f => f());
  assert.deepStrictEqual(posts, [{ version: 'v4' }]);
  assert.ok(els.crateNew, 'still showing until closed');

  const player = Object.assign(el('div'), { id: 'player', hidden: false, offsetHeight: 120 });
  await run({ updated: true, version: 'v5', notes: [] }, { player });
  assert.strictEqual(els.crateNew.style.bottom, 'calc(120px + 1rem)', "the player's controls stay uncovered");
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(shutil.which("node"), "node not on this Mac")
class Notice(unittest.TestCase):
    def test_the_notice_on_the_page(self):
        with tempfile.TemporaryDirectory() as t:
            js = os.path.join(t, "t.js")
            with open(js, "w") as f:
                f.write(NODE)
            r = subprocess.run(["node", js, os.path.join(HERE, "alive.js")], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("ok", r.stdout)


if __name__ == "__main__":
    unittest.main()
