"""Checks for The Crate's update (update.sh). Standard library only:

    python3 -m unittest test_update

A made-up GitHub (a bare git folder) and a copy of The Crate cloned from it stand in; launchctl is a stand-in that
only notes it was called. Nothing of yours is touched."""
from pathlib import Path
import os, shutil, subprocess, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def git(d, *a):
    return subprocess.run(["git", "-C", d, *a], capture_output=True, text=True, check=True).stdout.strip()


class Update(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.hub, self.work, self.app = (os.path.join(self.tmp, n) for n in ("hub.git", "work", "TheCrate"))
        bin_ = os.path.join(self.tmp, "bin")
        os.makedirs(bin_)
        with open(os.path.join(bin_, "launchctl"), "w") as f:  # notes the restart instead of doing it
            f.write(f'#!/bin/sh\necho "$@" >> "{self.tmp}/launchctl.txt"\n')
        os.chmod(os.path.join(bin_, "launchctl"), 0o755)
        self.env = {**os.environ, "HOME": self.tmp, "PATH": bin_ + ":" + os.environ["PATH"],
                    "GIT_CONFIG_GLOBAL": os.devnull}
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.hub], check=True)
        subprocess.run(["git", "clone", "-q", self.hub, self.work], check=True, capture_output=True)
        git(self.work, "config", "user.email", "t@t"), git(self.work, "config", "user.name", "t")
        shutil.copy(os.path.join(HERE, "update.sh"), self.work)
        self.put("install.sh", f'echo ran >> "{self.tmp}/install.txt"\n')
        self.put("sync.sh", "echo one\n")
        self.push("first")
        subprocess.run(["git", "clone", "-q", self.hub, self.app], check=True, capture_output=True)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def put(self, name, text):
        with open(os.path.join(self.work, name), "w") as f:
            f.write(text)

    def push(self, msg):
        git(self.work, "add", "-A"), git(self.work, "commit", "-qm", msg), git(self.work, "push", "-q", "origin", "main")

    def run_update(self):
        return subprocess.run(["/bin/zsh", os.path.join(self.app, "update.sh")], env=self.env).returncode

    def said(self, name):
        try:
            with open(os.path.join(self.tmp, name)) as f:
                return f.read()
        except OSError:
            return ""

    def test_steps_forward_and_restarts_the_page(self):
        self.put("sync.sh", "echo two\n")
        self.push("second")
        os.chmod(os.path.join(self.app, "sync.sh"), 0o755)  # as install.sh does: not counted as a change
        self.assertEqual(self.run_update(), 0)
        self.assertEqual(git(self.app, "rev-parse", "HEAD"), git(self.work, "rev-parse", "HEAD"))
        self.assertIn("kickstart -k", self.said("launchctl.txt"))
        self.assertEqual(self.said("install.txt"), "")
        self.assertIn("updated itself", Path(os.path.join(self.app, "update.log")).read_text())

    def test_installer_change_runs_the_install(self):
        self.put("install.sh", f'echo ran2 >> "{self.tmp}/install.txt"\n')
        self.push("helper")
        self.assertEqual(self.run_update(), 0)
        self.assertEqual(self.said("install.txt"), "ran2\n")
        self.assertEqual(self.said("launchctl.txt"), "")  # the install restarts the page itself

    def test_nothing_new_restarts_nothing(self):
        self.assertEqual(self.run_update(), 0)
        self.assertEqual(self.said("launchctl.txt"), "")

    def test_a_hand_changed_copy_is_left(self):
        self.put("sync.sh", "echo two\n")
        self.push("second")
        with open(os.path.join(self.app, "sync.sh"), "w") as f:
            f.write("echo mine\n")
        old = git(self.app, "rev-parse", "HEAD")
        self.assertEqual(self.run_update(), 1)
        self.assertEqual(git(self.app, "rev-parse", "HEAD"), old)
        self.assertEqual(Path(os.path.join(self.app, "sync.sh")).read_text(), "echo mine\n")
        self.assertIn("Couldn't update", Path(os.path.join(self.app, "update.log")).read_text().splitlines()[-1])

    def test_another_branch_is_left(self):
        git(self.app, "checkout", "-q", "-b", "mine")
        self.assertEqual(self.run_update(), 1)
        self.assertEqual(self.said("launchctl.txt"), "")


if __name__ == "__main__":
    unittest.main()
