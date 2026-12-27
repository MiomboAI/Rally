"""Isolated worker discovery, including negative evidence and disclosure limits."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from tools.dispatcher import inventory_discovery as discovery


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "sample"
        self.home.mkdir()
        self.enterContext(patch.dict(os.environ, PATH=str(self.home / "bin")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected process")))

    def file(self, name, text="sensitive"):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def inventory(self, config=None, sample=None, partial=False):
        rows, warning = discovery.discover(self.home, config or {}, sample or {})
        self.assertEqual(bool(warning), partial, warning)
        data = json.dumps([rows, warning])
        for forbidden in ("sensitive", str(self.home), "SKILL.md", ".json", ".toml"):
            self.assertNotIn(forbidden, data)
        result = {(row["kind"], row["harness"], row["name"]): row for row in rows}
        self.assertEqual(len(result), len(rows))
        return result

    def test_executables_are_evidence_only(self):
        for name in ("git", "make", "xcodebuild", "other"):
            self.file("bin/" + name).chmod(0o700)
        self.file("bin/java")
        config = dict(os="Darwin", capabilities={"git": "git", "build": "make", "other": "other"})
        sample = dict(at=time.time(), capabilities={"git": False, "build": True, "other": True},
                      harness_versions={"build": "tool 2.4.0 (sensitive)", "other": "/sensitive/1.0"})
        rows = self.inventory(config, sample)
        self.assertEqual({row["name"] for row in rows.values() if row["state"] == "detected"},
                         {"build", "make", "xcodebuild", "other"})
        self.assertEqual(rows["capability", "", "java"]["state"], "missing")
        self.assertEqual(rows["capability", "", "build"]["version"], "2.4.0")
        self.assertNotIn("version", rows["capability", "", "other"])
        self.assertEqual(rows["capability", "", "git"]["state"], "missing")
        self.assertEqual(rows["capability", "", "make"]["state"], "detected")
        for at in (None, time.time() - 180, time.time() + 180):
            row = self.inventory(config, dict(sample, at=at))["capability", "", "build"]
            self.assertEqual(row["state"], "unknown")
            self.assertNotIn("version", row)
        self.assertEqual([k[-1] for k in self.inventory()], ["git", "make"])

    def test_default_roots_and_nested_builtin(self):
        self.assertFalse(self.inventory())
        for harness, directory in discovery.SKILL_ROOTS.items():
            self.file(directory + "/example/SKILL.md")
        self.file(".agents/skills/.system/builtin/SKILL.md")
        self.file(".agents/skills/ignored/deep/SKILL.md")
        for harness, (path, table) in discovery.MCP_ROOTS.items():
            text = (f'[{table}.reader]\ncommand="sensitive"\n' if path.endswith(".toml")
                    else json.dumps({table: {"reader": {"url": "sensitive"}}}))
            self.file(path, text)
        rows = self.inventory()
        self.assertEqual(len(rows), len(discovery.SKILL_ROOTS) + len(discovery.MCP_ROOTS) + 1)
        self.assertIn(("skill", "shared", "builtin"), rows)
        for harness in discovery.SKILL_ROOTS:
            self.assertEqual(rows["skill", harness, "example"]["state"], "detected")
        for harness in discovery.MCP_ROOTS:
            self.assertEqual(rows["mcp", harness, "reader"]["state"], "registered")

    def test_synced_links_missing_and_disabled(self):
        source = self.file("library/demo/SKILL.md").parent
        folder = self.home / "sample/skills"
        folder.mkdir(parents=True)
        (folder / "demo").symlink_to(source)
        self.file("another/skills/custom/nested/SKILL.md")
        registry = {"servers": {"Café Tools": {"command": "sensitive", "env": {"name": "sensitive"}},
                                "paused": {"enabled": False}, "bad": "sensitive"}}
        (self.home / "sample/registry.json").symlink_to(self.file("library/config.json", json.dumps(registry)))
        view = dict(skills=[dict(directory="sample/skills", entries={"demo": "library/demo", "gone": "library/gone"}),
                            dict(directory="another/skills", entries={"custom/nested": "library/nested"})],
                    mcp=dict(registry="sample/registry.json", table="servers",
                             source="library/config.json", names=["lost", "Café Tools"]))
        rows = self.inventory(dict(sync={"example": view}))
        self.assertEqual({row["name"]: row["state"] for row in rows.values()},
                         {"demo": "detected", "nested": "detected", "gone": "missing", "lost": "missing",
                          "Café Tools": "registered", "paused": "disabled", "bad": "attention"})

    def test_local_linked_root_and_version_alias(self):
        self.file("library/v1/demo/SKILL.md")
        (self.home / "library/current").symlink_to("v1")
        (self.home / "entries").mkdir()
        (self.home / "entries/demo").symlink_to("../library/current/demo")
        (self.home / ".agents").mkdir()
        (self.home / ".agents/skills").symlink_to(self.home / "entries")
        self.assertEqual(self.inventory()["skill", "shared", "demo"]["state"], "detected")

    def test_no_link_escape_recursion_or_bad_paths(self):
        outside = self.file("../library/example/SKILL.md")
        folder = self.home / ".agents/skills"
        folder.mkdir(parents=True)
        (folder / "unsafe").symlink_to(outside.parent)
        (folder / "loop").symlink_to("loop")
        (folder / "linked").mkdir()
        (folder / "linked/SKILL.md").symlink_to(outside)
        (self.home / "parent").symlink_to(outside.parent.parent)
        self.assertFalse(self.inventory(dict(sync={"example": {"skills": [{"directory": "parent"},
                                                                          {"directory": "../library"}]}}),
                                        partial=True))

    def test_unreadable_and_oversized_registries_are_unknown(self):
        config = dict(sync={"example": dict(mcp=dict(registry="settings.json", table="tools", names=["desired"]))})
        key = ("mcp", "example", "desired")
        self.assertEqual(self.inventory(config)[key]["state"], "missing")
        for text in ("sensitive", "x" * (discovery.MAX_BYTES + 1), '{"tools":null}'):
            self.file("settings.json", text)
            self.assertEqual(self.inventory(config, partial=True)[key]["state"], "unknown")
        path = self.home / "settings.json"
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(self.inventory(config, partial=True)[key]["state"], "unknown")

    def test_invalid_names_and_truncation(self):
        harness, (path, table) = next((h, entry) for h, entry in discovery.MCP_ROOTS.items()
                                      if entry[0].endswith(".json"))
        self.file(path, json.dumps({table: {"bad/sensitive": {}, "sensitive\n": {}, "safe": {"disabled": True}}}))
        self.assertEqual(list(self.inventory(partial=True)), [("mcp", harness, "safe")])
        self.file(path, json.dumps({table: {f"name{i}": {"url": "sensitive"} for i in range(discovery.MAX_ROWS + 1)}}))
        self.assertEqual(len(self.inventory(partial=True)), discovery.MAX_ROWS)
