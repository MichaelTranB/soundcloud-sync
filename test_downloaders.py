"""The downloaders a fresh Mac gets by itself (app.tools: yt-dlp for SoundCloud, sockseek for Soulseek), and that no
top-level name in the app is quietly replaced further down (that is how they stopped installing: Dec 23)."""
import ast
import glob
import os
import tempfile
import unittest
from unittest import mock

import app

HERE = os.path.dirname(os.path.abspath(__file__))


class Downloaders(unittest.TestCase):
    def test_a_fresh_mac_gets_both(self):
        env = {k: v for k, v in os.environ.items() if k != "CRATE_NO_TOOLS"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(app, "DIR", tmp), \
                mock.patch.dict(os.environ, env, clear=True), mock.patch.object(app.subprocess, "run") as run:
            app.tools()
        self.assertEqual([os.path.basename(c.args[0][1]) for c in run.call_args_list], ["ytdlp.sh", "sockseek.sh"])

    def test_the_dj_tools_setup_does_not_stop_them(self):
        env = {k: v for k, v in os.environ.items() if k != "CRATE_NO_TOOLS"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(app, "DIR", tmp), \
                mock.patch.dict(os.environ, env, clear=True), mock.patch.object(app.subprocess, "run") as run, \
                mock.patch.object(app, "_tools", {"t": None, "sent": 1.0}):
            app.tools(("sockseek.sh",))
        self.assertEqual(run.call_count, 1)


class Names(unittest.TestCase):
    def test_no_top_level_name_is_set_to_something_else_further_down(self):
        twice = []
        for path in sorted(glob.glob(os.path.join(HERE, "*.py"))):
            if os.path.basename(path).startswith("test_"):
                continue
            seen = {}
            for node in ast.parse(open(path, encoding="utf-8").read()).body:
                if isinstance(node, ast.Assign):
                    names = [t.id for t in node.targets if isinstance(t, ast.Name)]
                elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    names = [node.name]
                else:
                    continue
                for n in names:
                    own = any(isinstance(x, ast.Name) and x.id == n and isinstance(x.ctx, ast.Load)
                              for x in ast.walk(node))  # (built on itself: the same thing, finished)
                    if n in seen and n != "_" and not (isinstance(node, ast.Assign) and own):
                        twice.append(f"{os.path.basename(path)}: {n} (lines {seen[n]} and {node.lineno})")
                    seen[n] = node.lineno
        self.assertEqual(twice, [])


if __name__ == "__main__":
    unittest.main()
