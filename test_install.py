"""A friend installs The Crate alone (Michael, Dec 21: "make this process much easier for my friends who are non
savvy"): the cloud's /get page copies the one line; get.sh, piped from main, waits for Apple's command line tools by
itself (no second paste) and still works when its text is pasted into Terminal instead of the line; install.sh's end
brings the page to the front and puts The Crate in the Dock once, on the first install only; the page's "One switch
left" card is the only Full Disk Access ask, shown only while a SoundCloud sign-in needs it, and done by itself.

Never runs get.sh or install.sh for real: a fake HOME, and every Mac command they call (xcode-select, git, open,
defaults, killall, osacompile...) stubbed by a script that only writes down how it was called.
    python3 -m unittest test_install
"""
import json, os, re, shutil, stat, subprocess, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")
ZSH = shutil.which("zsh")


def text(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class Stubs:
    """A temp HOME with a bin folder of stub commands, each logging its arguments to calls.log."""
    def __init__(self, case):
        self.dir = tempfile.mkdtemp()
        case.addCleanup(shutil.rmtree, self.dir, True)
        self.home = os.path.join(self.dir, "home")
        self.bin = os.path.join(self.dir, "bin")
        os.makedirs(self.home)
        os.makedirs(self.bin)
        self.log = os.path.join(self.dir, "calls.log")
        open(self.log, "w").close()

    def add(self, name, body=""):
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write('#!/bin/zsh\nprint -r -- "%s $*" >> "%s"\n%s\n' % (name, self.log, body))
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)

    def calls(self, name=None):
        with open(self.log) as f:
            lines = f.read().splitlines()
        return [l for l in lines if name is None or l.split(" ", 1)[0] == name]

    def env(self, **more):
        return {"HOME": self.home, "PATH": self.bin + ":/usr/bin:/bin", "TMPDIR": self.dir, "LANG": "en_US.UTF-8", **more}


@unittest.skipUnless(ZSH, "needs zsh")
class GetSh(unittest.TestCase):
    """get.sh: tiny, safe, one paste."""
    def setUp(self):
        self.s = Stubs(self)
        self.d = os.path.join(self.s.home, "TheCrate")
        # Apple's tools: in after XC_AFTER checks (none: there already); -p is the check
        self.s.add("xcode-select", 'if [ "$1" = -p ]; then n=$(( $(cat "%s/xc" 2>/dev/null || echo 0) + 1 )); '
                   'echo $n > "%s/xc"; [ $n -gt ${XC_AFTER:-0} ]; fi' % (self.s.dir, self.s.dir))
        self.s.add("sleep")
        # git clone makes the folder with an install.sh that only says it ran, and how
        self.s.add("git", 'if [ "$1" = clone ]; then [ -n "$GIT_FAIL" ] && exit 1; mkdir -p "$4/.git"; '
                   'print -r -- \'print -r -- "install.sh CRATE_OPEN=$CRATE_OPEN" >> "%s"\' > "$4/install.sh"; fi' % self.s.log)

    def run_get(self, how="pipe", **env):
        src = text("get.sh")
        args = {"pipe": [ZSH, "-f"], "pasted": [ZSH, "-f", "-i"]}[how]  # (pasted: Terminal reading it line by line)
        r = subprocess.run(args, input=src, capture_output=True, text=True, timeout=60,
                           env=self.s.env(CRATE_DIR=self.d, **env), cwd=self.s.home)
        return r, r.stdout + r.stderr

    def test_tools_there_downloads_and_installs_opening_the_page(self):
        r, out = self.run_get()
        self.assertEqual(r.returncode, 0, out)
        self.assertEqual(self.s.calls("xcode-select"), ["xcode-select -p"])
        self.assertIn("git clone -q https://github.com/MichaelTranB/soundcloud-sync.git " + self.d, self.s.calls("git"))
        self.assertEqual(self.s.calls("install.sh"), ["install.sh CRATE_OPEN=1"])
        self.assertIn("Downloading The Crate", out)

    def test_no_tools_yet_it_waits_for_them_then_carries_on(self):
        """The friend's second paste: gone. One line, a check every 10 s, then on to the install by itself."""
        r, out = self.run_get(XC_AFTER="4")
        self.assertEqual(r.returncode, 0, out)
        self.assertEqual(self.s.calls("xcode-select").count("xcode-select --install"), 1)
        self.assertEqual(set(self.s.calls("sleep")), {"sleep 10"})
        self.assertGreaterEqual(len(self.s.calls("sleep")), 3)
        self.assertEqual(self.s.calls("install.sh"), ["install.sh CRATE_OPEN=1"])
        self.assertIn("carries on by itself", out)
        self.assertNotIn("paste", out.lower())
        self.assertEqual(len([l for l in out.splitlines() if l.strip()]), 2, out)  # (the tools line, Downloading)

    def test_tools_never_come_it_stops_after_45_minutes_saying_what_to_do(self):
        r, out = self.run_get(XC_AFTER="100000")
        self.assertEqual(len(self.s.calls("sleep")), 270)  # 270 x 10 s = 45 minutes
        self.assertEqual(self.s.calls("git"), [])
        self.assertEqual(self.s.calls("install.sh"), [])
        self.assertIn("Apple command line tools are not in yet. Once they are, paste the line again.", out)
        self.assertNotEqual(r.returncode, 0)

    def test_installed_already_it_updates_in_place(self):
        os.makedirs(os.path.join(self.d, ".git"))
        with open(os.path.join(self.d, "install.sh"), "w") as f:
            f.write('print -r -- "install.sh CRATE_OPEN=$CRATE_OPEN" >> "%s"\n' % self.s.log)
        r, out = self.run_get()
        self.assertEqual(r.returncode, 0, out)
        self.assertEqual(self.s.calls("git"), ["git -C %s pull -q --ff-only" % self.d])
        self.assertEqual(self.s.calls("install.sh"), ["install.sh CRATE_OPEN=1"])

    def test_no_internet_says_so_and_installs_nothing(self):
        r, out = self.run_get(GIT_FAIL="1")
        self.assertIn("Could not download it. Check the internet and try again.", out)
        self.assertEqual(self.s.calls("install.sh"), [])
        self.assertNotEqual(r.returncode, 0)

    def test_its_text_pasted_into_terminal_works_too(self):
        """Dec 21: a friend pasted get.sh's text, not the line: "zsh: event not found: /bin/zsh". Now the same paste,
        line by line into an interactive zsh, installs with no error, and never closes their Terminal (no exit)."""
        r, out = self.run_get("pasted", XC_AFTER="2")
        for bad in ("event not found", "unmatched", "command not found", "parse error", "no such file"):
            self.assertNotIn(bad, out.lower())
        self.assertEqual(self.s.calls("install.sh"), ["install.sh CRATE_OPEN=1"])

    def test_it_stays_tiny_and_safe(self):
        """Piped from main into every friend's Mac: short, nothing that needs a password or removes anything, one
        address only, and nothing a paste trips on (! is zsh history, an apostrophe opens a quote)."""
        src = text("get.sh")
        self.assertLess(len(src.splitlines()), 30)
        self.assertLess(len(src.encode()), 2500)
        self.assertNotIn("!", src)
        self.assertNotIn("'", src)
        code = "\n".join(l.split("  #")[0] for l in src.splitlines() if not l.startswith("#"))
        for word in ("sudo", "rm ", "exit", "eval", "chmod", "curl", "osascript", "defaults"):
            self.assertNotIn(word, code)
        self.assertEqual(set(re.findall(r"https://[^\s\"]+", src)),
                         {"https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh",
                          "https://github.com/MichaelTranB/soundcloud-sync.git"})
        body = src[src.index("\n{\n"):]
        self.assertTrue(body.rstrip().endswith("}"))  # one block: a half-downloaded copy runs nothing

    def test_one_line_everywhere(self):
        """The line the /get page copies is get.sh's own and the README's."""
        line = re.search(r"export const LINE = '([^']+)'", text("cloud/src/get.js")).group(1)
        self.assertIn("#   " + line + "\n", text("get.sh"))
        self.assertIn("\n" + line + "\n", text("README.md"))

    def test_the_mac_app_never_carries_the_installers(self):
        """The Mac app installs itself: build-app.sh leaves get.sh and install.sh out (test_macapp checks the built app)."""
        leave = re.search(r"^LEAVE='([^']+)'", text("mac/build-app.sh"), re.M).group(1)
        for name in ("get.sh", "install.sh", "uninstall.sh", "crate-helper.c"):
            self.assertRegex(name, "^(%s)$" % leave)


@unittest.skipUnless(ZSH, "needs zsh")
class InstallEnd(unittest.TestCase):
    """install.sh's last part: The Crate in Applications, the Dock once, the page in front."""
    MARK = '# "The Crate" in Applications'

    def setUp(self):
        self.s = Stubs(self)
        self.dir = os.path.join(self.s.home, "TheCrate")
        os.makedirs(self.dir)
        open(os.path.join(self.dir, "icon.png"), "w").close()
        self.dock = os.path.join(self.s.dir, "dock")
        self.browser = os.path.join(self.s.dir, "Browsers", "Safari.app")
        os.makedirs(self.browser)
        self.s.add("osacompile", 'mkdir -p "$2/Contents/Resources"')
        self.s.add("sips")
        self.s.add("iconutil", 'touch "$5"')
        self.s.add("rm")
        self.s.add("defaults", 'if [ "$1" = read ]; then cat "%s" 2>/dev/null; else print -r -- "$5" >> "%s"; fi'
                   % (self.dock, self.dock))
        self.s.add("killall")
        self.s.add("open")
        self.s.add("curl")
        self.s.add("sleep")
        self.s.add("osascript", 'print -r -- "%s"' % self.browser)
        src = text("install.sh")
        self.tail = src[src.index(self.MARK):]

    def run_end(self, **env):
        r = subprocess.run([ZSH, "-f"], input='DIR="%s"\n' % self.dir + self.tail, capture_output=True, text=True,
                           timeout=30, env=self.s.env(**env))
        return r, r.stdout + r.stderr

    def test_first_install_opens_the_page_in_front_and_adds_the_dock_icon(self):
        r, out = self.run_end(CRATE_OPEN="1")
        self.assertEqual(r.returncode, 0, out)
        app = os.path.join(self.s.home, "Applications", "The Crate.app")
        self.assertTrue(os.path.isdir(app))
        adds = [c for c in self.s.calls("defaults") if c.startswith("defaults write com.apple.dock persistent-apps -array-add")]
        self.assertEqual(len(adds), 1)
        self.assertIn("<string>file://%s/</string>" % app.replace(" ", "%20"), adds[0])
        self.assertEqual(self.s.calls("killall"), ["killall Dock"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".in-dock")))
        self.assertTrue(self.s.calls("curl"))  # (waits for the page to answer before opening it)
        self.assertEqual(self.s.calls("open"), ["open http://localhost:4780", "open -a " + self.browser])
        self.assertIn("Done.", out)

    def test_never_twice_never_on_an_update(self):
        self.run_end(CRATE_OPEN="1")
        self.run_end(CRATE_OPEN="1")  # (the line pasted again)
        self.run_end()  # (an update: update.sh runs install.sh again)
        adds = [c for c in self.s.calls("defaults") if " write " in c]
        self.assertEqual(len(adds), 1)
        self.assertEqual(self.s.calls("killall"), ["killall Dock"])

    def test_taken_out_of_the_dock_it_stays_out(self):
        """Removed from Dock and Applications, then installed again: the app comes back, the Dock icon doesn't."""
        self.run_end(CRATE_OPEN="1")
        os.rename(os.path.join(self.s.home, "Applications", "The Crate.app"), os.path.join(self.s.dir, "gone.app"))
        self.run_end(CRATE_OPEN="1")
        self.assertTrue(os.path.isdir(os.path.join(self.s.home, "Applications", "The Crate.app")))
        self.assertEqual(len([c for c in self.s.calls("defaults") if " write " in c]), 1)

    def test_in_the_dock_already_it_adds_none(self):
        with open(self.dock, "w") as f:
            f.write('"_CFURLString" = "file:///Users/x/Applications/The%20Crate.app/";\n')
        self.run_end(CRATE_OPEN="1")
        self.assertEqual([c for c in self.s.calls("defaults") if " write " in c], [])
        self.assertEqual(self.s.calls("killall"), [])

    def test_an_update_opens_nothing(self):
        self.run_end()
        self.assertEqual(self.s.calls("open"), [])
        self.assertEqual(self.s.calls("osascript"), [])

    def test_no_full_disk_access_drag_line_the_page_asks_instead(self):
        r, out = self.run_end(CRATE_OPEN="1")
        self.assertNotIn("Full Disk Access", out)
        src = text("install.sh")
        self.assertNotIn("Last step", src)
        self.assertNotIn("Privacy_AllFiles", src)  # (the card's button opens it: app.open_for_setup)
        self.assertNotIn("Turn it on once", src)
        self.assertIn(".in-dock", text(".gitignore"))


def card_js(expr):
    """index.html's One switch left code, run in node with a stand-in page."""
    html = text("index.html")
    part = html[html.index("const FDA_RE ="):html.index("// The one line up top while")]
    code = """
const SERVICE = { 'open.spotify.com': 'Spotify', 'music.apple.com': 'Apple Music' };
const host = u => { try { return new URL(u).hostname; } catch (e) { return ''; } };
const NODL = false; let last = null, opened = [], now = 1000; Date.now = () => now;
const els = {}; const $ = id => els[id] || (els[id] = { id, hidden: true, textContent: '', cls: new Set(),
  classList: { toggle(c, on) { on ? els[id].cls.add(c) : els[id].cls.delete(c); } } });
const call = (u, b) => (opened.push([u, b]), Promise.resolve({})); const toast = () => {};
global.setTimeout = () => 0;
%s
console.log(JSON.stringify(%s));
""" % (part, expr)
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise AssertionError(r.stderr[-600:])
    return json.loads(r.stdout)


SC = {"playlist": "https://soundcloud.com/me/sets/gig", "service": "", "saved": [{"url": "https://soundcloud.com/me/sets/gig"}],
      "browser": "safari", "signIn": "blocked", "problem": "Originals need Full Disk Access turned on for Crate Helper.",
      "helper": True, "fdaName": "Crate Helper"}


@unittest.skipUnless(NODE, "needs node")
class OneSwitchLeft(unittest.TestCase):
    def need(self, **change):
        return card_js("needsFda(%s)" % json.dumps({**SC, **change}))

    def test_only_while_a_soundcloud_sign_in_needs_it(self):
        self.assertTrue(self.need())
        self.assertTrue(self.need(signIn="missing"))  # (the sync's own log said it was refused)
        sp = {"playlist": "https://open.spotify.com/playlist/x", "service": "spotify",
              "saved": [{"url": "https://open.spotify.com/playlist/x"}]}
        self.assertFalse(self.need(**sp))  # friends who paste Spotify or Apple Music links never see it
        self.assertFalse(self.need(**{**sp, "service": "apple", "playlist": "https://music.apple.com/us/playlist/y",
                                      "saved": [{"url": "https://music.apple.com/us/playlist/y"}]}))
        self.assertFalse(self.need(playlist="", saved=[]))  # nothing added yet: nothing needs it yet
        self.assertFalse(self.need(browser="none"))  # no sign-in picked
        self.assertFalse(self.need(signIn="ok"))  # (a stale log line once access works)
        self.assertTrue(self.need(**{**sp, "saved": sp["saved"] + [{"url": "https://soundcloud.com/a/sets/b"}]}))

    def test_one_button_and_done_by_itself(self):
        out = card_js("""(() => {
          const s = %s; paintFda(s); const a = [$('fda').hidden, $('fdaHead').textContent, $('fdaLine').textContent, $('fdaGo').hidden];
          $('fdaGo').onclick();
          paintFda({ ...s, signIn: 'ok', problem: '' }); const b = [$('fda').hidden, $('fdaHead').textContent, [...$('fda').cls]];
          now += 4100; paintFda({ ...s, signIn: 'ok', problem: '' }); const c = $('fda').hidden;
          return [a, opened, b, c];
        })()""" % json.dumps(SC))
        self.assertEqual(out[0], [False, "One switch left", "Drag Crate Helper into the list and switch it on.", False])
        self.assertEqual(out[1], [["/api/open", {"what": "fda"}]])  # (app.open_for_setup: the list, and Crate Helper in Finder)
        self.assertEqual(out[2], [False, "Switched on ✓", ["done"]])
        self.assertTrue(out[3])

    def test_the_mac_app_names_itself(self):
        out = card_js("(() => { paintFda(%s); return [$('fdaLine').textContent, $('fdaPic').textContent]; })()"
                      % json.dumps({**SC, "fdaName": "The Crate"}))
        self.assertEqual(out, ["Drag The Crate into the list and switch it on.", "The Crate"])

    def test_one_home_for_it(self):
        """The card is the only Full Disk Access ask: not a Get started step, not the banner too."""
        html = text("index.html")
        self.assertNotIn("Turn on Full Disk Access", html)
        self.assertIn("FDA_RE.test(s.problem || '') ? '' : s.problem", html)  # (paintSign: the banner leaves it to the card)
        self.assertIn("  paintSign(s);\n  paintFda(s);\n", html)  # (every 3 s state check repaints it)
        self.assertIn('<h2 id="fdaHead">One switch left</h2>', html)
        self.assertIn('<button id="fdaGo">Open the setting</button>', html)


class Opener(unittest.TestCase):
    def test_open_the_setting_opens_the_list_and_shows_crate_helper(self):
        import app
        with mock.patch.object(app.subprocess, "run") as run, mock.patch.object(app, "HELPER", "/x/Crate Helper.app"), \
                mock.patch.object(app.os.path, "exists", lambda p: p == "/x/Crate Helper.app"):
            self.assertEqual(app.open_for_setup("fda"), "")
        self.assertEqual([c.args[0] for c in run.call_args_list],
                         [["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"],
                          ["open", "-R", "/x/Crate Helper.app"]])


if __name__ == "__main__":
    unittest.main()
