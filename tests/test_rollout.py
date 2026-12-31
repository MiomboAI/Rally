"""Run guarded upgrade commands against two disposable local Git histories."""
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import release
from tools.dispatcher import rollout
from tools.dispatcher.store import Store


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, "-c", "user.name=operator",
                                    "-c", "user.email=operator@example.com", *args],
                                   text=True, timeout=10).strip()


class RolloutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.source = self.home / "fixture"
        self.checkout = self.home / "projects/rally/Rally"
        self.installed = self.home / ".local/share/rally-tools"
        for repo in (self.source, self.checkout):
            repo.mkdir(parents=True)
            git(repo, "init", "-q", "-b", "main")
        (self.source / "README.md").write_text("fixture")
        git(self.source, "add", ".")
        git(self.source, "commit", "-qm", "initial")
        git(self.checkout, "remote", "add", "origin", str(self.source))
        git(self.checkout, "fetch", "-q", "origin", "main")
        git(self.checkout, "merge", "-q", "--ff-only", "FETCH_HEAD")
        self.initial = git(self.checkout, "rev-parse", "HEAD")
        for path in (release.SCOPE, release.WORKER, release.RUN):
            item = self.source / path
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_text("fixture")
        (self.source / release.RUN).chmod(0o755)
        shutil.copy(release.__file__, self.source / "tools/release.py")
        self.commit()
        self.node = dict(worker=str(self.checkout / release.WORKER), worker_name=platform.node(),
                         helper=["fixture"], os="Linux")
        self.config = dict(nodes={"node-a": self.node}, desk_name="coordinator", state=str(self.home))
        local = patch.object(rollout.wire, "invoke", side_effect=self.local_helper)
        self.helper = local.start()
        self.addCleanup(local.stop)

    def commit(self):
        git(self.source, "add", ".")
        git(self.source, "commit", "-qm", "revision")
        self.revision = git(self.source, "rev-parse", "HEAD")

    def install_fixture(self):
        path = self.installed / release.RUN
        path.parent.mkdir(parents=True)
        path.write_text("existing installation")
        path.chmod(0o755)

    def local_helper(self, argv, timeout):
        self.assertEqual(argv[:-1], ["fixture"])
        return subprocess.check_output(["sh", "-c", argv[-1]], cwd=self.home,
                                       env=dict(os.environ, HOME=str(self.home)), timeout=timeout)

    def audit(self, apply=False):
        return rollout.run(self.config, self.revision, apply)

    def test_read_only_and_missing_installation(self):
        self.assertFalse(self.audit()["verified"])
        command = self.helper.call_args.args[0][-1]
        self.assertNotIn("git fetch", command)
        self.assertNotIn("--apply", command)
        self.assertFalse(self.audit(True)["verified"])
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), self.initial)
        self.assertFalse(self.installed.exists())

    def test_managed_service_tracks_canonical_receiver_without_a_cli_install(self):
        self.install_fixture()
        template = Path(release.__file__).resolve().parents[1] / "templates/rally-managed.conf"
        commands = [line.removeprefix("ExecStart=") for line in template.read_text().splitlines()
                    if line.startswith("ExecStart=")]
        self.assertEqual(commands[:-1], [""])
        argv = [word.replace("%h", str(self.home)) for word in shlex.split(commands[-1])]
        self.assertEqual(argv[-1], "serve")
        for version in ("first", "second"):
            (self.source / "tools/request.py").write_text(
                f"import sys\nassert sys.argv[1:] == ['--version']\nprint({version!r})\n")
            self.commit()
            report = self.audit(True)
            self.assertTrue(report["verified"], report)
            # Exercise the receiver entry point without opening a listener.
            output = subprocess.check_output([*argv[:-1], "--version"], cwd=self.checkout,
                                             env=dict(os.environ, HOME=str(self.home)), text=True, timeout=10)
            self.assertEqual(output.strip(), version)
            self.assertFalse((self.home / ".local/bin/rally").exists())

    def test_apply_verify_and_preserve_previous_launcher(self):
        self.install_fixture()
        first = self.audit(True)
        self.assertTrue(first["verified"], first)
        row = first["nodes"]["node-a"]
        launcher = Path(row["launcher"])
        self.assertEqual(launcher.parent, self.installed / "releases" / self.revision)
        self.assertEqual(launcher.resolve(), launcher.parent / release.RUN)
        self.assertEqual(launcher.read_text(), "fixture")
        self.assertFalse(self.audit()["verified"])  # Policy still names the previous route.
        self.node["launcher"] = str(launcher)
        self.assertTrue(self.audit()["verified"])
        self.assertTrue(self.audit(True)["verified"])
        (self.source / release.RUN).write_text("updated fixture")
        self.commit()
        second = self.audit(True)
        self.assertTrue(second["verified"])
        updated = Path(second["nodes"]["node-a"]["launcher"])
        self.assertEqual(updated.read_text(), "updated fixture")
        self.assertEqual(launcher.read_text(), "fixture")
        self.assertEqual((self.installed / release.RUN).read_text(), "existing installation")
        self.assertEqual(json.loads(Path(first["evidence"]).read_text())["nodes"]["node-a"], row)

    def test_enrolled_desktop_publishes_only_versioned_release(self):
        self.installed.mkdir(parents=True)
        marker = self.installed / "native.json"
        marker.write_text("preserve")
        with patch.object(release, "git", side_effect=lambda *args: subprocess.check_output(
                ["git", "-C", self.source, *args], timeout=5)):
            files = release.manifest(self.revision)
            with self.assertRaisesRegex(ValueError, "tools/install.py"):
                release.launcher(self.home, self.revision, files, True)
            path = release.launcher(self.home, self.revision, files, True, enrollment=marker)
            self.assertEqual(path, release.launcher(self.home, self.revision, files, False, enrollment=marker))
            self.assertEqual(Path(path).resolve(), self.installed / "releases" / self.revision / release.RUN)
            self.assertFalse((self.installed / release.RUN).exists())
            self.assertEqual(marker.read_text(), "preserve")

    def test_tamper_never_replaced(self):
        self.install_fixture()
        row = self.audit(True)["nodes"]["node-a"]
        self.node["launcher"] = row["launcher"]
        target = Path(row["launcher"]).parent / release.SCOPE
        target.write_text("changed")
        self.assertFalse(self.audit()["verified"])
        self.assertFalse(self.audit(True)["verified"])
        self.assertEqual(target.read_text(), "changed")

    def desktop_update(self):
        # Exercise the generated Git checks on a Linux fixture. The release
        # verifier has separate Darwin coverage below.
        node = dict(self.node, os="Darwin")
        line = rollout.command(node, node["worker_name"], self.revision, self.checkout, True, None)
        line = line.replace('test "$(uname -s)" = Darwin', 'true')
        line = line.split(" && python3 -I -B tools/release.py")[0]
        return subprocess.run(["sh", "-c", line], cwd=self.home, timeout=10,
                              env=dict(os.environ, HOME=str(self.home)), capture_output=True).returncode

    def test_desktop_accepts_update_but_refuses_renames_and_deletions(self):
        self.assertEqual(self.desktop_update(), 0)
        before = self.revision
        original = self.source / "README.md"
        renamed = self.source / "renamed.md"
        original.rename(renamed)
        self.commit()
        self.assertNotEqual(self.desktop_update(), 0)
        renamed.unlink()
        self.commit()
        self.assertNotEqual(self.desktop_update(), 0)
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), before)
        self.assertEqual((self.checkout / "README.md").read_text(), "fixture")

    def test_desktop_preserves_legacy_launcher_even_if_its_replacement_exists(self):
        legacy = self.source / release.LEGACY_RUN
        (self.source / release.RUN).rename(legacy)
        self.commit()
        self.assertEqual(self.desktop_update(), 0)
        before = self.revision
        legacy.rename(self.source / release.RUN)
        self.commit()
        self.assertNotEqual(self.desktop_update(), 0)
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), before)
        self.assertEqual((self.checkout / release.LEGACY_RUN).read_text(), "fixture")
        self.assertFalse((self.checkout / release.RUN).exists())

    def test_desktop_preserves_ignored_files_and_refuses_type_changes(self):
        (self.checkout / ".git/info/exclude").write_text("notes.md\n")
        (self.checkout / "notes.md").write_text("keep")
        (self.source / "notes.md").write_text("incoming")
        self.commit()
        self.assertNotEqual(self.desktop_update(), 0)
        self.assertEqual((self.checkout / "notes.md").read_text(), "keep")
        (self.source / "notes.md").unlink()
        readme = self.source / "README.md"
        readme.unlink()
        readme.symlink_to("target")
        self.commit()
        self.assertNotEqual(self.desktop_update(), 0)
        self.assertEqual((self.checkout / "README.md").read_text(), "fixture")

    def test_wrong_route_dirty_checkout_and_malformed_hash(self):
        self.install_fixture()
        with self.assertRaises(ValueError):
            rollout.run(self.config, "main", True)
        self.helper.assert_not_called()
        with patch.dict(self.node, worker_name="node-b"):
            self.assertFalse(self.audit(True)["verified"])
        (self.checkout / "README.md").write_text("preserve me")
        self.assertFalse(self.audit(True)["verified"])
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), self.initial)
        self.assertEqual((self.checkout / "README.md").read_text(), "preserve me")

    def test_probe_only_checkout_and_full_matrix_on_missing_route(self):
        git(self.checkout, "fetch", "-q", "origin", "main")
        git(self.checkout, "merge", "-q", "--ff-only", "FETCH_HEAD")
        with patch.object(release.platform, "system", return_value="Darwin"), \
                patch.object(Path, "home", return_value=self.home), \
                patch.object(Path, "cwd", return_value=self.checkout), \
                patch.object(release, "git", side_effect=lambda *args: subprocess.check_output(
                    ["git", "-C", self.checkout, *args], timeout=5)):
            observed = release.check(self.revision, True)
        self.assertIsNone(observed["launcher"])
        self.assertFalse(self.installed.exists())
        self.node.update(os="Darwin", protocol="run")
        self.config["nodes"]["node-b"] = dict(self.node, worker_name="node-b", helper=[])
        with patch.object(rollout.wire, "framed", return_value=json.dumps(observed).encode()) as frame:
            result = self.audit()
        self.assertFalse(result["verified"])
        self.assertTrue(result["nodes"]["node-a"]["ok"])
        self.assertFalse(result["nodes"]["node-b"]["ok"])
        frame.assert_called_once()

    def test_stage_is_detached_repeatable_and_preserves_dirty_candidate(self):
        self.install_fixture()
        git(self.source, "branch", "review/one")
        first = rollout.run(self.config, self.revision, stage="review/one")
        self.assertTrue(first["verified"], first)
        self.assertEqual(first["stage"], "review/one")
        row = first["nodes"]["node-a"]
        path = self.checkout.parent / "worktrees" / ("Rally+candidate-" + self.revision)
        self.assertEqual(row["worker"], str(path / release.WORKER))
        self.assertEqual(Path(row["launcher"]).read_text(), "fixture")
        self.assertEqual(git(path, "branch", "--show-current"), "")
        self.assertEqual(git(path, "rev-parse", "HEAD"), self.revision)
        self.assertTrue(rollout.run(self.config, self.revision, stage="review/one")["verified"])
        (path / release.WORKER).write_text("preserve")
        self.assertFalse(rollout.run(self.config, self.revision, stage="review/one")["verified"])
        self.assertEqual((path / release.WORKER).read_text(), "preserve")
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), self.initial)
        self.assertEqual(git(self.checkout, "branch", "--show-current"), "main")
        self.assertEqual(git(self.checkout, "status", "--porcelain"), "")

    def test_stage_requires_exact_tip_safe_branch_and_installed_launcher(self):
        for branch in ("", "-q", "bad name", "bad;command", "ref:path", "wrong..ref", "x/.y", "x.lock"):
            with self.assertRaises(ValueError):
                rollout.run(self.config, self.revision, stage=branch)
        with self.assertRaises(ValueError):
            rollout.run(self.config, self.revision, True, stage="review")
        self.helper.assert_not_called()
        git(self.source, "branch", "review")
        self.assertFalse(rollout.run(self.config, self.revision, stage="review")["verified"])
        self.install_fixture()
        self.assertFalse(rollout.run(self.config, self.initial, stage="review")["verified"])
        self.assertFalse((self.checkout.parent / "worktrees").exists())
        self.assertFalse((self.installed / "releases").exists())

    def test_stage_rejects_existing_unrelated_paths(self):
        self.install_fixture()
        git(self.source, "branch", "review")
        candidate = rollout.candidate(self.checkout, self.revision)
        candidate.parent.mkdir()
        candidate.symlink_to(self.checkout)
        self.assertFalse(rollout.run(self.config, self.revision, stage="review")["verified"])
        self.assertTrue(candidate.is_symlink())
        self.assertFalse((self.installed / "releases").exists())

    def test_candidate_config_requires_idle_store_and_rechecks_routes(self):
        self.install_fixture()
        git(self.source, "branch", "review")
        report = rollout.run(self.config, self.revision, stage="review")
        store = Store(self.home / "dispatcher.sqlite")
        self.addCleanup(store.db.close)
        private = rollout.candidate_config(self.config, report, store)
        self.assertNotIn("jobs", private)
        self.assertEqual(private["state"], self.config["state"])
        self.assertNotEqual(private["nodes"]["node-a"]["worker"], self.node["worker"])
        self.assertEqual(private["nodes"]["node-a"]["launcher"], report["nodes"]["node-a"]["launcher"])
        task = store.submit({"project": "sample"})
        with self.assertRaises(ValueError):
            rollout.candidate_config(self.config, report, store)
        store.cancel(task)
        report["nodes"]["node-a"]["worker"] = self.node["worker"]
        with self.assertRaises(ValueError):
            rollout.candidate_config(self.config, report, store)

    def test_stage_probe_only_linked_worker(self):
        git(self.source, "branch", "review")
        git(self.checkout, "fetch", "-q", "origin", "refs/heads/review")
        worktree = rollout.candidate(self.checkout, self.revision)
        git(self.checkout, "worktree", "add", "-q", "--detach", worktree, self.revision)
        with patch.object(release.platform, "system", return_value="Darwin"), \
                patch.object(Path, "home", return_value=self.home), \
                patch.object(Path, "cwd", return_value=worktree), \
                patch.object(release, "git", side_effect=lambda *args: subprocess.check_output(
                    ["git", "-C", worktree, *args], timeout=5)):
            observed = release.check(self.revision, False, stage=True)
        self.node.update(os="Darwin", protocol="run")
        with patch.object(rollout.wire, "framed", return_value=json.dumps(observed).encode()):
            report = rollout.run(self.config, self.revision, stage="review")
        self.assertTrue(report["verified"])
        row = report["nodes"]["node-a"]
        self.assertEqual(row["worker"], str(worktree / release.WORKER))
        self.assertIsNone(row["launcher"])
        self.assertFalse(self.installed.exists())
