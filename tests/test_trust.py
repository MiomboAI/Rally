"""Folder-trust pre-seeding: exact workspace, preserved stores, no overrides."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.dispatcher import trust

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = None


class TrustTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.work = self.home / "projects/sample/worktrees/example"
        self.work.mkdir(parents=True)
        # A real linked checkout: primary clone plus a worktree of it.
        self.primary = self.home / "projects/sample/sample"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.primary)], check=True)
        subprocess.run(["git", "-C", str(self.primary), "-c", "user.email=t@example.invalid",
                        "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x"],
                       check=True)
        self.work.rmdir()
        subprocess.run(["git", "-C", str(self.primary), "worktree", "add", "-q",
                        "-b", "example", str(self.work)], check=True)

    def test_codex_seeds_workspace_and_primary_and_is_idempotent(self):
        config = self.home / ".codex/config.toml"
        config.parent.mkdir()
        config.write_text('[tui]\nscreen_reader_detection_done = true\n')
        result = trust.seed(self.home, "codex", self.work)
        self.assertEqual(result["trusted"], [str(self.work), str(self.primary)])
        self.assertEqual(result["seeded"], result["trusted"])
        text = config.read_text()
        self.assertIn("screen_reader_detection_done = true", text)
        if tomllib:
            data = tomllib.loads(text)
            for path in result["trusted"]:
                self.assertEqual(data["projects"][path]["trust_level"], "trusted")
        again = trust.seed(self.home, "codex", self.work)
        self.assertEqual(again["seeded"], [])
        self.assertEqual(config.read_text(), text)

    def test_codex_creates_store_and_inserts_into_existing_section(self):
        result = trust.seed(self.home, "codex", self.work)
        self.assertEqual(len(result["seeded"]), 2)
        other = self.home / "projects/sample/worktrees/other"
        config = self.home / ".codex/config.toml"
        config.write_text(config.read_text() + '[projects."%s"]\n' % other)
        seeded = trust.seed(self.home, "codex", other)
        self.assertEqual(seeded["seeded"], [str(other)])
        if tomllib:
            data = tomllib.loads(config.read_text())
            self.assertEqual(data["projects"][str(other)]["trust_level"], "trusted")

    def test_codex_never_overrides_untrusted_or_malformed(self):
        config = self.home / ".codex/config.toml"
        config.parent.mkdir()
        config.write_text('[projects."%s"]\ntrust_level = "untrusted"\n' % self.work)
        with self.assertRaisesRegex(ValueError, "explicitly marked"):
            trust.seed(self.home, "codex", self.work)
        self.assertIn("untrusted", config.read_text())
        config.write_text("[projects.\n")
        with self.assertRaisesRegex(ValueError, "malformed"):
            trust.seed(self.home, "codex", self.work)
        self.assertEqual(config.read_text(), "[projects.\n")

    def test_claude_preserves_store_and_is_idempotent(self):
        config = self.home / ".claude.json"
        config.write_text(json.dumps({"oauthAccount": {"id": "keep"},
                                      "projects": {"/elsewhere": {"hasTrustDialogAccepted": True}}}))
        result = trust.seed(self.home, "claude-code", self.work, environ={})
        self.assertEqual(result["trusted"], [str(self.work)])
        self.assertEqual(result["seeded"], [str(self.work)])
        data = json.loads(config.read_text())
        self.assertEqual(data["oauthAccount"], {"id": "keep"})
        self.assertTrue(data["projects"]["/elsewhere"]["hasTrustDialogAccepted"])
        self.assertTrue(data["projects"][str(self.work)]["hasTrustDialogAccepted"])
        self.assertEqual(trust.seed(self.home, "claude-code", self.work, environ={})["seeded"], [])

    def test_claude_creates_store_and_refuses_malformed(self):
        result = trust.seed(self.home, "claude-code", self.work, environ={})
        self.assertEqual(result["seeded"], [str(self.work)])
        config = self.home / ".claude.json"
        config.write_text("{not json")
        with self.assertRaisesRegex(ValueError, "malformed"):
            trust.seed(self.home, "claude-code", self.work, environ={})
        self.assertEqual(config.read_text(), "{not json")
        config.write_text(json.dumps({"projects": []}))
        with self.assertRaisesRegex(ValueError, "malformed"):
            trust.seed(self.home, "claude-code", self.work, environ={})

    def test_pi_is_explicit_noop_and_unknown_harness_refused(self):
        result = trust.seed(self.home, "pi", self.work)
        self.assertEqual(result["mechanism"], "none-known")
        self.assertEqual(result["seeded"], [])
        with self.assertRaisesRegex(ValueError, "unknown harness"):
            trust.seed(self.home, "other", self.work)
        with self.assertRaisesRegex(ValueError, "absolute"):
            trust.seed(self.home, "codex", "relative/path")


if __name__ == "__main__":
    unittest.main()
