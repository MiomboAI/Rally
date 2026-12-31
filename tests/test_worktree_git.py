"""Private commits and resumable work using ordinary local Git fixtures."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import rally_sandbox
from dispatcher import worker, worktree_git


class PrivateWorktreeTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.scratch = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "LC_ALL": "C"}
        self.shop = self.home / "projects/sample"
        self.repo = self.shop / "example"
        self.work = self.shop / "worktrees/order-example"
        self.repo.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "file.txt").write_text("base\n")
        self.git("add", "file.txt")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("worktree", "add", "-b", "lane/example", str(self.work), "HEAD")
        self.state = worktree_git.location(self.home, "sample", self.work.name)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def inspect(self, action):
        return subprocess.run([sys.executable, "-I", "-B", str(TOOLS / "dispatcher/worktree_git.py"),
                               "sample", self.work.name, action], cwd=self.repo, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def verify(self):
        args = dict(worker=platform.node(), scope="worktree", workspace=str(self.work), branch="lane/example")
        with patch.object(Path, "home", return_value=self.home):
            return worker.execute("verify-workspace", args)

    def sandbox(self, command, run="a"):
        script = """
import sys,subprocess,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import rally_sandbox
plan = rally_sandbox.write_set(Path.home(), "sample", sys.argv[2], run=sys.argv[3]*32,
                            access="worktree", workspace=Path.cwd())
env = rally_sandbox.enter(plan, os.environ, Path.home())
def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, env=env).stdout.strip()
""" + command
        env = dict(self.env, GIT_DIR=str(self.repo / ".git"), GIT_INDEX_FILE=str(self.repo / ".git/index"))
        child = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(TOOLS), str(self.scratch), run],
                               cwd=self.work, env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(child.returncode, 0, child.stderr)
        return child.stdout.strip()

    @unittest.skipUnless(rally_sandbox.landlock_abi() >= rally_sandbox.MIN_ABI, "kernel lacks Landlock")
    def test_commits_persist_on_retry_with_read_only_access_from_host(self):
        self.git("remote", "add", "origin", "example")
        # A canonical hook should never be inherited by a confined commit.
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o700)
        self.assertEqual(self.verify()["scope"], "worktree")
        index = self.repo / ".git/worktrees" / self.work.name / "index"
        original = index.read_bytes()
        first = self.sandbox("""
assert git("branch", "--show-current") == "lane/example"
assert git("remote") == ""
Path("file.txt").write_text("first\\n")
git("add", "file.txt")
git("commit", "-m", "first commit")
print(git("rev-parse", "HEAD"))
""")
        self.assertNotEqual(first, self.base)
        self.assertTrue(self.verify()["verified"])
        self.assertIn("first commit", self.inspect("log"))
        self.assertEqual(self.inspect("status"), "## lane/example")
        self.assertIn("+first", self.inspect("diff"))
        second = self.sandbox("""
print(git("rev-parse", "HEAD"))
Path("file.txt").write_text("second\\n")
git("commit", "-am", "second commit")
Path("more.txt").write_text("staged\\n")
git("add", "more.txt")
Path("file.txt").write_text("unstaged\\n")
""", run="b")
        self.assertEqual(first, second)
        self.assertIn("second commit", self.inspect("log"))
        self.assertIn("+second", self.inspect("diff"))
        self.assertIn("+staged", self.inspect("staged"))
        self.assertIn("+unstaged", self.inspect("unstaged"))
        self.assertEqual(self.git("rev-parse", "lane/example"), self.base)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertEqual(index.read_bytes(), original)
        self.assertIn(str(self.work), self.git("worktree", "list"))
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("cat-file", "-e", first)

    @unittest.skipUnless(rally_sandbox.landlock_abi() >= rally_sandbox.MIN_ABI, "kernel lacks Landlock")
    def test_writes_stay_in_checkout_and_private_git_state(self):
        self.sandbox("""
w = Path.cwd()
repo = w.parents[1] / "example"
private = Path(env["GIT_DIR"])
assert not private.is_relative_to(w.parents[1])
for path in [repo / "file.txt", repo / ".git/HEAD", repo / ".git/objects/attempt",
             repo / ".git/worktrees/order-example/index", w.parent / "attempt", private.parent / "binding.json"]:
    try:
        path.write_text("outside")
    except PermissionError:
        continue
    raise AssertionError(path)
""")
        with self.assertRaisesRegex(ValueError, "scratch"):
            rally_sandbox.write_set(self.home, "sample", self.repo, access="worktree", workspace=self.work, run="a" * 32)

    def test_reuses_original_index_and_refuses_changed_base_without_overwriting(self):
        (self.work / "file.txt").write_text("already staged\n")
        self.git("add", "file.txt", cwd=self.work)
        self.assertTrue(self.verify()["verified"])
        self.assertIn("already staged", self.inspect("staged"))
        before = (self.state / "binding.json").read_bytes()
        self.git("commit", "-qm", "host changed base", cwd=self.work)
        failed = self.verify()
        self.assertFalse(failed["verified"])
        self.assertIn("base changed", failed["reason"])
        self.assertEqual((self.state / "binding.json").read_bytes(), before)
        self.assertIn("already staged", self.inspect("staged"))

    def test_private_state_never_replaces_existing_link(self):
        self.state.parent.mkdir(parents=True)
        self.state.symlink_to(self.scratch)
        self.assertFalse(self.verify()["verified"])
        self.assertEqual(list(self.scratch.iterdir()), [])
