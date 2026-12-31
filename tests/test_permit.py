"""One-use launcher admission in a synthetic home. No terminal sessions or agents."""
import contextlib
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import rally_run
import rally_sandbox
from dispatcher import permit, scope, worker
from rally_adapters import ADAPTERS


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.work = self.home / "projects/sample/worktrees/example"
        self.work.mkdir(parents=True)
        self.scratch = self.work / "scratch"
        self.scratch.mkdir()
        self.run_id = "a" * 32
        self.harness, command = next(iter(ADAPTERS.items()))
        self.binary = self.home / "bin" / command
        self.binary.parent.mkdir()
        self.binary.write_text("# synthetic executable")
        self.binary.chmod(0o700)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), CLAUDE_CONFIG_DIR="",
                                     PATH=str(self.binary.parent) + os.pathsep + os.environ["PATH"]))
        self.enterContext(patch.object(scope, "STATE", self.home / ".local/state/rally-lanes"))
        self.enterContext(patch.object(scope, "group", return_value=Path(scope.unit(self.run_id))))
        self.enterContext(patch.object(Path, "cwd", return_value=self.work))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.addCleanup(os.umask, os.umask(0o077))
        subprocess.run(["git", "init", "-q", "-b", "example", "--separate-git-dir",
                        self.home / "repository", self.work], check=True)
        self.argv = ["--project", "sample", "--harness", self.harness, "--run-id", self.run_id,
                     "--memory-mib", "256", "--worktree", "example", "--tmux", "sample-123456789abc-g1",
                     "--", command, "--", "fixture"]
        self.flags = ["--run-id", self.run_id, "--project", "sample", "--harness", self.harness,
                      "--tmpdir", str(self.scratch), "--", str(self.binary), "--", "fixture"]
        self.request = dict(run=self.run_id, worker=platform.node(), workspace=str(self.work),
                            branch="example", digest=permit.digest(self.argv), expires=time.time() + 80)

    def bind(self):
        permit.prepare(self.request)
        permit.consume(self.run_id, self.argv, self.work)
        permit.bind(self.run_id, self.flags)

    def test_declaration_identity_expiry_and_single_claim(self):
        for change in (dict(worker=""), dict(expires=time.time() - 1), dict(branch="other")):
            with self.assertRaises(ValueError):
                permit.prepare(self.request | change)
        self.assertEqual(permit.prepare(self.request),
                         {"prepared": self.run_id, "trust": None})

    def test_prepare_seeds_folder_trust_for_named_harness(self):
        result = permit.prepare(self.request | {"harness": "claude-code"})
        self.assertEqual(result["trust"]["seeded"], [str(self.work)])
        data = json.loads((self.home / ".claude.json").read_text())
        self.assertTrue(data["projects"][str(self.work)]["hasTrustDialogAccepted"])
        with self.assertRaisesRegex(ValueError, "unknown harness"):
            permit.prepare(self.request | {"run": "b" * 32, "harness": "other"})
        with self.assertRaises(FileExistsError):
            permit.prepare(self.request)
        with self.assertRaises(ValueError):
            permit.consume(self.run_id, self.argv + ["changed"], self.work)
        permit.consume(self.run_id, self.argv, self.work)
        with self.assertRaises(FileExistsError):
            permit.consume(self.run_id, self.argv, self.work)

    def test_branch_change_before_claim_and_before_entry(self):
        permit.prepare(self.request)
        with patch.object(permit.subprocess, "check_output", return_value="changed"):
            with self.assertRaisesRegex(ValueError, "wrong branch"):
                permit.consume(self.run_id, self.argv, self.work)
        permit.consume(self.run_id, self.argv, self.work)
        permit.bind(self.run_id, self.flags)
        with patch.object(permit.subprocess, "check_output", return_value="changed"):
            with self.assertRaisesRegex(ValueError, "wrong branch"), permit.enter(self.run_id, self.flags):
                self.fail("entered after branch changed")

    def test_verify_workspace_names_branch_mismatch(self):
        self.assertTrue(permit.verify_workspace(str(self.work), "example")["verified"])
        with self.assertRaisesRegex(ValueError, "wrong branch: expected 'other'.*'example'"):
            permit.verify_workspace(str(self.work), "other")
        result = worker.execute("verify-workspace", {"worker": platform.node(),
                                           "workspace": str(self.work), "branch": "example"})
        self.assertTrue(result["verified"])
        with self.assertRaisesRegex(ValueError, "wrong branch"):
            worker.execute("verify-workspace", {"worker": platform.node(),
                                      "workspace": str(self.work), "branch": "other"})

    def mount(self, key="sample"):
        external = self.enterContext(tempfile.TemporaryDirectory())
        path = self.home / "projects" / key
        volume = Path(external).resolve() / "projects" / key
        volume.parent.mkdir(parents=True)
        path.rename(volume)
        path.symlink_to(volume, target_is_directory=True)
        self.request["mounts"] = {key: str(volume)}
        return volume

    def test_same_suffix_needs_exact_authority_at_every_stage(self):
        volume = self.mount()
        mounts = self.request["mounts"]
        with self.assertRaises(ValueError):
            permit.verify_workspace(str(self.work), "example")
        self.assertTrue(permit.verify_workspace(str(self.work), "example", mounts)["verified"])
        with self.assertRaisesRegex(ValueError, "wrong branch"):
            permit.verify_workspace(str(self.work), "other", mounts)
        permit.prepare(self.request)
        physical = self.work.resolve()
        with patch.object(rally_run, "scratch_base", return_value=physical), \
                patch.object(rally_run, "preflight"), patch.object(subprocess, "check_output", return_value="example"), \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as launch:
            self.assertEqual(rally_run.main(self.argv), 0)
        command = launch.call_args.args[0]
        self.assertEqual(command[command.index("-c") + 1], str(physical))
        self.assertIn("RALLY_WORKDIR=" + str(physical), command)
        flags = command[command.index("--run-id"):]
        with patch.object(Path, "cwd", return_value=physical), patch.object(rally_sandbox, "enter",
                return_value={}) as enter, patch.object(os, "execvpe") as execute:
            rally_sandbox.main(flags)
            execute.assert_called_once()
        self.assertEqual(enter.call_args.args[0].workshop, str(volume))
        self.assertTrue(permit.entered(self.run_id))

    def test_mounted_worktree_respects_logical_distrust(self):
        self.mount()
        config = self.home / ".codex/config.toml"
        config.parent.mkdir()
        original = '[projects."%s"]\ntrust_level = "untrusted"\n' % self.work
        config.write_text(original)
        with self.assertRaisesRegex(ValueError, "explicitly marked"):
            permit.prepare(self.request | {"harness": "codex"})
        self.assertEqual(config.read_text(), original)
        self.assertFalse(permit.directory(self.run_id).exists())

    def test_mounted_worktrees_granted_and_rechecked_on_entry(self):
        volume = self.mount("sample/worktrees")
        self.scratch.chmod(0o700)
        self.bind()
        placement = rally_sandbox.write_set(self.home, "sample", self.scratch.resolve(),
                                         mounts=self.request["mounts"])
        self.assertIn(str(volume), [g.path for g in placement.grants])
        self.assertNotIn(str(volume.parent), [g.path for g in placement.grants])
        link = self.work.parent
        link.unlink()
        link.mkdir()
        with self.assertRaises(ValueError), permit.enter(self.run_id, self.flags):
            self.fail("substitution accepted")
        self.assertFalse(permit.entered(self.run_id))

    def test_unknown_status_reports_never_started(self):
        result = worker.execute("status", {"run": self.run_id, "session": "sample-123456789abc-g1"})
        self.assertIn("unknown", result)
        self.assertFalse(result["admitted"])
        self.assertFalse(result["entered"])
        self.assertFalse(result["session_present"])

    def test_handoff_rechecks_pane_identity_and_path(self):
        self.bind()
        for change in (patch.object(scope, "group", return_value=Path("other.scope")),
                       patch.object(Path, "cwd", return_value=self.home),
                       patch.dict(os.environ, PATH=str(self.work)),
                       patch.object(permit.time, "time", return_value=self.request["expires"] + 1)):
            with change, self.assertRaises(ValueError), permit.enter(self.run_id, self.flags):
                self.fail("entered wrong pane")
        with self.assertRaises(ValueError), permit.enter(self.run_id, self.flags + ["changed"]):
            self.fail("entered changed command")
        self.binary.write_text("changed executable")
        with self.assertRaises(ValueError), permit.enter(self.run_id, self.flags):
            self.fail("entered changed binary")

    def test_receipt_is_incomplete_until_confinement_returns(self):
        self.bind()
        run = self.run_id
        status = scope.STATE / run / "status.json"
        status.parent.mkdir()
        status.write_text(json.dumps({"unit": scope.unit(run), "run": run}))
        with permit.enter(run, self.flags):
            self.assertFalse(worker.execute("status", {"run": run})["entered"])
        self.assertTrue(worker.execute("status", {"run": run})["entered"])
        with self.assertRaises(FileExistsError), permit.enter(run, self.flags):
            self.fail("entered twice")

    def test_failed_confinement_never_marks_entry_or_executes(self):
        self.bind()
        with patch.object(rally_sandbox, "enter", side_effect=rally_sandbox.SandboxError("denied")) as enter, \
                patch.object(os, "execvpe") as execute:
            self.assertEqual(rally_sandbox.main(self.flags), rally_sandbox.EXIT_REFUSED)
            enter.assert_called_once()
            execute.assert_not_called()
        self.assertFalse(permit.entered(self.run_id))

    def test_launcher_pins_binary_and_environment_for_existing_terminal_server(self):
        permit.prepare(self.request)
        with patch.object(rally_run, "scratch_base", return_value=self.work), \
                patch.object(rally_run, "preflight"), \
                patch.object(subprocess, "check_output", return_value="example"), \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as launch:
            self.assertEqual(rally_run.main(self.argv), 0)
        launch.assert_called_once()
        command = launch.call_args.args[0]
        self.assertEqual(command[:3], ["systemd-run", "--user", "--scope"])
        self.assertIn("--unit=rally-tmux-" + self.run_id + ".scope", command)
        self.assertIn("--expand-environment=no", command)
        self.assertEqual(command[command.index("tmux") - 1:command.index("tmux") + 2],
                         ["--", "tmux", "new-session"])
        self.assertLess(command.index("new-session"), command.index("watch"))
        self.assertIn("PATH=" + os.environ["PATH"], command)
        self.assertIn("HOME=" + str(self.home), command)
        self.assertEqual(command[-3:], [str(self.binary), "--", "fixture"])
        self.assertEqual(command[command.index("-c") + 1], str(self.work))

    def test_launcher_refuses_binary_in_project_grant(self):
        permit.prepare(self.request)
        self.binary.rename(self.work / self.binary.name)
        with patch.object(rally_run, "scratch_base", return_value=self.work), \
                patch.object(rally_run, "preflight"), patch.dict(os.environ, PATH=str(self.work)), \
                patch.object(subprocess, "check_output", return_value="example"), \
                patch.object(subprocess, "run") as launch:
            self.assertEqual(rally_run.main(self.argv), rally_run.EXIT_REFUSED)
        launch.assert_not_called()

    @unittest.skipUnless(rally_sandbox.landlock_abi() >= rally_sandbox.MIN_ABI, "kernel lacks Landlock")
    def test_receipt_survives_real_landlock_in_child(self):
        self.bind()
        script = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import rally_sandbox
from dispatcher import permit, scope
run, flags = sys.argv[2], json.loads(sys.argv[3])
scope.group = lambda: Path(scope.unit(run))
placement = rally_sandbox.write_set(Path.home(), "sample", Path.cwd() / "scratch")
with permit.enter(run, flags):
    rally_sandbox.enter(placement, os.environ, Path.home())
    assert not permit.entered(run)
"""
        proc = subprocess.run([sys.executable, "-I", "-c", script, str(TOOLS), self.run_id, json.dumps(self.flags)],
                              cwd=self.work, timeout=15, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(permit.entered(self.run_id))

    @unittest.skipUnless(rally_sandbox.landlock_abi() >= rally_sandbox.MIN_ABI, "kernel lacks Landlock")
    def test_read_only_lane_denies_project_and_inputs_allows_own_return(self):
        result = scope.STATE / "returns" / self.run_id
        inputs = scope.STATE / "inputs" / self.run_id
        result.mkdir(parents=True)
        inputs.mkdir(parents=True)
        (inputs / "data").write_text("unchanged")
        with tempfile.TemporaryDirectory(dir="/tmp") as scratch:
            script = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import rally_sandbox
placement = rally_sandbox.write_set(Path.home(), "sample", sys.argv[2], run=sys.argv[3],
                                 access="read-only", workspace=Path.cwd())
env = rally_sandbox.enter(placement, os.environ, Path.home())
inputs = Path(env["RALLY_INPUT_DIR"])
assert (inputs / "data").read_text() == "unchanged"
for path in (Path.cwd() / "changed", Path.cwd().parents[1] / "changed", inputs / "data"):
    try:
        path.write_text("changed")
    except PermissionError:
        continue
    raise AssertionError("read-only grant failed")
(Path(env["RALLY_RETURN_DIR"]) / "review.md").write_text("verified")
"""
            proc = subprocess.run([sys.executable, "-I", "-c", script, str(TOOLS), scratch, self.run_id],
                                  cwd=self.work, timeout=15, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((result / "review.md").read_text(), "verified")
