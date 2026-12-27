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
            "fh-run --project sample", "python3 -I tools/fh_sandbox.py", "sh launch.sh",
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
            self.assertEqual(job_lint.main(["--submit", str(TEMPLATE)]), 7)
            run.assert_called_once_with(
                [sys.executable, "-I", str(ROOT / "tools/dispatch.py"), "--config",
                 str(ROOT / "dispatcher.json"), "submit", "--project=sample", "--task=Check the documentation links."],
                cwd=ROOT, stdin=subprocess.DEVNULL,
            )

    def test_unreadable_input_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.invoke("--submit", Path(directory) / "missing.job")
            self.assertEqual(result.returncode, 2)
            self.assertFalse(json.loads(result.stderr)["valid"])


if __name__ == "__main__":
    unittest.main()
