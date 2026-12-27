"""Offline guidance must never manage the harness's home files."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"


class InstructionsTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.target = self.home / "AGENTS.md"

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-I", "-S", str(TOOLS / "rally"),
                                 "--config", str(self.home / "broken.json"), "instructions", *args],
                                cwd=self.home, capture_output=True, env=dict(HOME=str(self.home), PATH=""), text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def test_portable_guide_needs_no_config_or_home_setup(self):
        guide = (TOOLS / "dispatcher/instructions.md").read_text()
        self.assertIn("tools/skills/rally/SKILL.md", guide)
        self.assertEqual(self.cli("--guide"), guide)
        self.assertEqual(list(self.home.iterdir()), [])
        (self.home / "broken.json").write_text("invalid")
        self.target.write_bytes(b"External owner")
        self.assertEqual(self.cli(), guide)
        self.cli("--guide", "--check", code=1)
        self.cli("--write", code=1)
        self.cli("--adopt", code=1)
        self.assertEqual(self.target.read_bytes(), b"External owner")

    def test_missing_optional_integrations(self):
        result = json.loads(self.cli("--check"))
        self.assertTrue(result["ok"])
        self.assertTrue(result["bundled_skill"])
        self.assertEqual(result["rally_skill"], [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_read_only_diagnostics(self):
        self.target.write_text("Private notes.\nThe coordinator's dispatcher is the **only route**.\n"
                               "Never start a lane\nlocally.")
        legacy = self.home / ".agents/skills/sample-router/SKILL.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("A lane plan ready to propose, never a launch. Submit a reviewed profile.")
        current = self.home / ".agents/skills/rally"
        current.symlink_to(TOOLS / "skills/rally", target_is_directory=True)
        before = {path: path.read_bytes() for path in (self.target, legacy)}
        report = self.cli("--check", code=1)
        result = json.loads(report)
        self.assertFalse(result["ok"])
        self.assertEqual(result["rally_skill"], ["~/.agents/skills/rally/SKILL.md"])
        self.assertNotIn("Private notes", report)
        self.assertEqual(result["conflicts"], [
            dict(path="~/AGENTS.md", rules=["coordinator-required", "local-work-blocked"]),
            dict(path="~/.agents/skills/sample-router/SKILL.md", rules=["proposal-only", "profile-required"]),
        ])
        self.assertEqual(before, {path: path.read_bytes() for path in before})
        self.assertTrue(current.is_symlink())

    def test_unreadable_source_reported(self):
        self.target.write_bytes(b"\xff")
        result = json.loads(self.cli("--check", code=1))
        self.assertEqual(result["unreadable"], ["~/AGENTS.md"])
        self.assertEqual(self.target.read_bytes(), b"\xff")
