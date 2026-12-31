"""A scheduler can submit an order but cannot forward arbitrary shell input."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import job_lint


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools/job_lint.py"
TEMPLATE = ROOT / "automations/dispatcher/submit.job"
VALID = TEMPLATE.read_text().strip()


class JobLintCLI(unittest.TestCase):
    def invoke(self, *args, stdin=None):
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], input=stdin,
                              text=True, capture_output=True, timeout=10)

    def test_example_is_accepted_without_submitting(self):
        result = self.invoke(TEMPLATE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"valid": True})

    def test_stdin_accepts_one_literal_request_only(self):
        result = self.invoke("-", stdin=VALID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["valid"])
        for payload in (VALID + "\x00", VALID + "\n" + " " * 512 + "anything"):
            with self.subTest(payload=payload):
                self.assertEqual(self.invoke("--submit", "-", stdin=payload).returncode, 1)

    def test_refuse_direct_launch_and_shell_syntax(self):
        for body in (
            "", "tmux new-session", "tmux send-keys", "ssh node-a command", "lane_record.py launch",
            "rally-run --project sample", "python3 -I tools/rally_sandbox.py", "sh launch.sh",
            "python3 -I tools/dispatcher/worker.py", "run: " + VALID, json.dumps({"run": VALID}),
            VALID + " --force", VALID + "\n" + VALID, VALID + "; exit", VALID + " && true",
            VALID + " | tee file", VALID + " # note", VALID + "$(true)", VALID + "`true`",
            VALID + "/path", VALID + "a" * 64,
            VALID.replace("sample", "-h"),
            VALID.replace("task", "command"),
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                job_lint.arguments(body)

    def test_submit_reconstructs_trusted_argv_and_propagates_exit_status(self):
        with patch.object(job_lint.subprocess, "run") as run:
            run.return_value.returncode = 7
            key = "a" * 32
            path = ROOT / "peer.json"
            self.assertEqual(job_lint.main(["--submit", "--config", str(path), "--key", key, str(TEMPLATE)]), 7)
            run.assert_called_once_with(
                [sys.executable, "-I", "-B", str(ROOT / "tools/request.py"), "--config",
                 str(path), "submit", "--key", key, "--project=sample", "--task=Check the documentation links."],
                cwd=ROOT, stdin=subprocess.DEVNULL,
            )

    def test_occurrences_reuse_one_key_and_never_depend_on_a_scheduler_loop(self):
        with patch.object(job_lint.subprocess, "run") as run:
            run.return_value.returncode = 2
            for occurrence in ("check/1", "check/1", "check/2"):
                self.assertEqual(job_lint.main(["--submit", "--occurrence", occurrence, str(TEMPLATE)]), 2)
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(commands[0], commands[1])
            self.assertNotEqual(commands[1], commands[2])
            for command in commands:
                self.assertRegex(command[command.index("--key")+1], "^[a-f0-9]{32}$")
                self.assertNotIn("dispatch.py", " ".join(command))
        for flag, value in (("--key", "bad"), ("--occurrence", "check && evil")):
            self.assertEqual(self.invoke("--submit", flag, value, TEMPLATE).returncode, 1)
        with self.assertRaises(ValueError):
            job_lint.arguments('{"task":"one","task":"two"}')

    def test_existing_private_roster_override_keeps_its_identity(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(job_lint, "ROOT", Path(directory)):
            root = Path(directory)
            self.assertIsNone(job_lint.roster(None))
            (root / "dispatcher.json").write_text(json.dumps(dict(rally_config="example.json")))
            self.assertEqual(job_lint.roster(None), root / "example.json")
            self.assertEqual(job_lint.roster(root / "explicit.json"), root / "explicit.json")

    def test_unreadable_input_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.invoke("--submit", Path(directory) / "missing.job")
            self.assertEqual(result.returncode, 2)
            self.assertFalse(json.loads(result.stderr)["valid"])


if __name__ == "__main__":
    unittest.main()
