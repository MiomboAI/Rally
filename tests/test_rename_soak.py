"""Legacy fh- soak compatibility for the rally- rename.

Every path here is a mixed-generation state a real fleet passes
through during rollout: old lanes under new code, rollback to a
pre-rename release, legacy state/cache directories, brief dialect.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import release  # noqa: E402
from dispatcher import mailbox, record, rollout, scope, worktree_git  # noqa: E402
import rally_policy  # noqa: E402

RUN = "a" * 32


class ScopeIdentity(unittest.TestCase):
    def status(self, unit):
        return {"run": RUN, "admitted": True, "entered": True,
                "unit": unit, "cgroup": "/user.slice/" + unit,
                "limits": scope.limits(512)}

    def test_matches_both_generations(self):
        self.assertTrue(scope.matches(self.status(f"rally-lane-{RUN}.scope"), RUN, 512))
        self.assertTrue(scope.matches(self.status(f"fh-lane-{RUN}.scope"), RUN, 512))

    def test_matches_rejects_mixed_generation(self):
        status = self.status(f"rally-lane-{RUN}.scope")
        status["cgroup"] = f"/user.slice/fh-lane-{RUN}.scope"
        self.assertFalse(scope.matches(status, RUN, 512))

    def test_populated_accepts_legacy_cgroup(self):
        with tempfile.TemporaryDirectory() as tmp:
            group = Path(tmp) / f"fh-lane-{RUN}.scope"
            group.mkdir()
            (group / "cgroup.events").write_text("populated 1\n")
            with mock.patch.object(scope, "CGROUPS", Path(tmp)):
                self.assertTrue(scope.populated(RUN, str(group)))


class Generation(unittest.TestCase):
    def test_generation_detection(self):
        self.assertEqual(release.generation({release.RUN: (None, True)}),
                         (release.LAUNCHERS, release.RUN))
        self.assertEqual(release.generation({release.LEGACY_RUN: (None, True)}),
                         (("fh-run",), release.LEGACY_RUN))

    def fixture_repo(self, tmp, legacy):
        repo = Path(tmp) / "repo"
        (repo / "tools" / "dispatcher").mkdir(parents=True)
        (repo / "templates").mkdir()
        script = "fh_run.py" if legacy else "rally_run.py"
        scope_name = "fh-lane.scope.in" if legacy else "rally-lane.scope.in"
        (repo / "tools" / script).write_text("#!/usr/bin/env python3\n")
        (repo / "tools" / script).chmod(0o755)
        (repo / "tools" / "dispatcher" / "worker.py").write_text("# worker\n")
        (repo / "templates" / scope_name).write_text("[Scope]\n")
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "x"],
                       check=True, env=env)
        revision = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        return repo, revision

    def test_manifest_and_publish_both_generations(self):
        for legacy in (True, False):
            with tempfile.TemporaryDirectory() as tmp:
                repo, revision = self.fixture_repo(tmp, legacy)
                cwd = os.getcwd()
                os.chdir(repo)
                try:
                    files = release.manifest(revision)
                    base = Path(tmp) / "rally-tools"
                    base.mkdir()
                    lock = Path(tmp) / "lock"
                    lock.write_text("")
                    launcher = release.publish(base, revision, files, True, lock=lock)
                finally:
                    os.chdir(cwd)
                target = base / "releases" / revision
                if legacy:
                    self.assertEqual(Path(launcher).name, "fh-run")
                    self.assertFalse(os.path.lexists(target / "rally-run"))
                    self.assertEqual(os.readlink(target / "fh-run"), "tools/fh_run.py")
                else:
                    self.assertEqual(Path(launcher).name, "rally-run")
                    self.assertEqual(os.readlink(target / "rally-run"), "tools/rally_run.py")
                    self.assertEqual(os.readlink(target / "fh-run"), "tools/rally_run.py")


class LegacyDirectories(unittest.TestCase):
    def test_tool_home_legacy_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertEqual(rally_policy.tool_home_base(home),
                             home / ".cache/rally-sandbox")
            (home / ".cache/fh-sandbox").mkdir(parents=True)
            (home / ".cache/rally-sandbox").mkdir(parents=True)
            self.assertEqual(rally_policy.tool_home_base(home),
                             home / ".cache/fh-sandbox")

    def test_state_legacy_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".local/state/fh-lanes").mkdir(parents=True)
            (home / ".local/state/rally-lanes").mkdir(parents=True)
            with mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(scope._state_dir(), home / ".local/state/fh-lanes")
            self.assertEqual(
                worktree_git.location(home, "proj", "tree"),
                home / ".local/state/fh-lanes/worktree-git/proj/tree")

    def test_broken_symlink_legacy_selection_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".local/state").mkdir(parents=True)
            (home / ".cache").mkdir(parents=True)
            (home / ".local/state/fh-lanes").symlink_to(home / "gone")
            (home / ".cache/fh-sandbox").symlink_to(home / "gone")
            with mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(scope._state_dir(), home / ".local/state/fh-lanes")
            self.assertEqual(
                worktree_git.location(home, "proj", "tree"),
                home / ".local/state/fh-lanes/worktree-git/proj/tree")
            self.assertEqual(rally_policy.tool_home_base(home),
                             home / ".cache/fh-sandbox")

    def test_mailbox_legacy_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".cache/fh-sandbox/proj/state").mkdir(parents=True)
            self.assertEqual(mailbox.projects(home), ["proj"])
            self.assertEqual(
                mailbox.local_project(home),
                "")  # XDG_STATE_HOME unset in test env


class BriefDialect(unittest.TestCase):
    def test_brief_names_both_env_generations(self):
        job = {"targets": {"node-a": "/home/sample/projects/sample/worktrees/tree"}, "project": "sample",
               "harness": "fixture", "purpose": "Do it.", "input_digest": "d",
               "scope": "read-only", "order_id": "o"}
        attempt = {"machine": "node-a", "run": RUN, "mib": 512,
                   "session": "sample-" + "b" * 12 + "-g1"}
        node = {"launcher": "/releases/x/fh-run"}
        with mock.patch.object(record, "dispatch_command", return_value=["fixture"]):
            argv = record.command(node, job, attempt, restored=True)
        brief = argv[-1]
        for prefix in ("FH", "RALLY"):
            for label in ("INPUT", "RETURN", "CHECKPOINT"):
                self.assertIn(f"{prefix}_{label}_DIR", brief)
        job["proof"] = True
        with mock.patch.object(record, "dispatch_command", return_value=["fixture"]):
            proof = record.command(node, job, attempt, restored=False)[-1]
        self.assertIn(f".fh-answer-{RUN}", proof)


class RolloutChecks(unittest.TestCase):
    def test_darwin_stages_launcher_renames_in_a_separate_checkout(self):
        node = {"os": "Darwin", "worker": "/Users/sample/projects/rally/Rally/tools/dispatcher/worker.py"}
        checkout = Path("/Users/sample/projects/rally/Rally")
        command = rollout.command(node, "mac", "c" * 40, checkout, False, "main")
        self.assertIn("git worktree add --quiet --detach", command)
        self.assertIn("--stage", command)
        self.assertNotIn("merge --ff-only", command)

    def test_selected_verify_accepts_compat_launcher(self):
        revision = "c" * 40
        launcher = f"/home/sample/.local/share/rally-tools/releases/{revision}/rally-run"
        report = {"ok": True, "worker_name": "node-a", "os": "Linux",
                  "revision": revision, "launcher": launcher,
                  "worker": "/home/sample/projects/rally/Rally/tools/dispatcher/worker.py",
                  "files": 10, "tree": "d" * 40}
        node = {"os": "Linux",
                "launcher": f"/home/sample/.local/share/rally-tools/releases/{revision}/fh-run"}
        result = rollout.verify(report, node, "node-a", revision,
                                report["worker"], launcher, True)
        self.assertEqual(result["launcher"], launcher)


if __name__ == "__main__":
    unittest.main()
