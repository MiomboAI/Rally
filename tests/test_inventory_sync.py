"""Verify optional registrations against worker-local receipts during sync."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.dispatcher import inventory_links, inventory_mcp, inventory_store, sync_local


class OptionalRegistrations(unittest.TestCase):
    def setUp(self):
        # Fixture libraries and registries are private even with a shared default mask.
        self.addCleanup(os.umask, os.umask(0o077))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.state = self.home / ".local/state/rally"
        self.state.mkdir(parents=True, mode=0o700)
        self.directory = "sample/skills"
        self.skills = self.home / self.directory
        self.skills.mkdir(parents=True, mode=0o700)
        self.source = self.home / "library/demo"
        self.source.mkdir(parents=True)
        self.marker = self.source / "SKILL.md"
        self.marker.write_text("Example")
        self.marker.chmod(0o600)
        self.link = self.skills / "extra"
        self.link.symlink_to(self.source)
        self.registry = "sample/settings.json"
        self.settings = self.home / self.registry
        self.server = {"command": "private-command"}
        self.write_settings(extra=self.server)
        view = dict(skills=dict(directory=self.directory, entries={}),
                    mcp=dict(registry=self.registry, table="servers", names=[]))
        self.views = {"sample-a": view, "sample-b": view}

    def write_settings(self, **servers):
        self.settings.write_text(json.dumps(dict(servers=servers)))

    def inspect(self):
        reports = sync_local.inspect(self.home, self.views)
        self.assertNotIn("private-command", json.dumps(reports))
        return reports["sample-a"]

    def record(self, kind, target, digest):
        operation = dict(kind=kind, harness="sample-a", name="extra", action="install")
        result = inventory_store.record(self.home, "sample", kind, operation,
                                        lambda: (target, "extra", digest, "done"))
        self.assertTrue(result["ok"])

    def receipts(self):
        with sync_local.directory(self.home, Path(self.directory)) as fd:
            digest, _ = inventory_links.inspect_link(fd, "extra")
        self.record("skill", self.directory, digest)
        self.record("mcp", self.registry, inventory_mcp.digest(self.server))

    def test_exact_receipts_are_optional_and_checked_once(self):
        self.assertEqual(self.inspect()["issues"], ["unexpected skill/extra", "unexpected server/extra"])
        self.assertFalse(list(self.state.iterdir()))
        self.receipts()
        with patch.object(inventory_store, "owners", wraps=inventory_store.owners) as read:
            reports = sync_local.inspect(self.home, self.views)
            read.assert_called_once_with(self.home)
        self.assertTrue(all(not row["issues"] and not row["missing"] for row in reports.values()))
        self.link.unlink()
        self.write_settings()
        report = self.inspect()
        self.assertFalse(report["issues"] or report["missing"])

    def test_modified_link_or_server_does_not_match(self):
        self.receipts()
        replacement = self.home / "replacement"
        replacement.mkdir()
        (replacement / "SKILL.md").write_text("Another skill")
        self.link.unlink()
        self.link.symlink_to(replacement)
        self.write_settings(extra=dict(self.server, disabled=True))
        self.assertEqual(self.inspect()["issues"], ["unexpected skill/extra", "unexpected server/extra"])

    def test_owned_link_with_missing_or_redirected_marker_stays_visible(self):
        self.receipts()
        self.marker.unlink()
        self.assertEqual(self.inspect()["issues"], ["unexpected skill/extra"])
        self.marker.symlink_to(self.settings)
        self.assertEqual(self.inspect()["issues"], ["unexpected skill/extra"])

    def test_receipts_do_not_authorize_siblings_or_different_paths(self):
        self.receipts()
        (self.skills / "other").symlink_to(self.source)
        self.write_settings(extra=self.server, other=self.server)
        self.assertEqual(self.inspect()["issues"], ["unexpected skill/other", "unexpected server/other"])
        self.views["sample-a"]["mcp"]["registry"] = "sample/other.json"
        (self.home / "sample/other.json").write_text(json.dumps({"servers": {"extra": self.server}}))
        self.assertIn("unexpected server/extra", self.inspect()["issues"])

    def test_required_entries_still_match_the_declaration(self):
        self.receipts()
        other = self.home / "library/required"
        other.mkdir()
        (other / "SKILL.md").write_text("Required")
        (self.home / "library/required.json").write_text(
            json.dumps({"servers": {"extra": {"command": "different"}}}))
        view = self.views["sample-a"]
        view["skills"]["entries"] = {"extra": "library/required"}
        view["mcp"].update(names=["extra"], source="library/required.json")
        self.assertEqual(self.inspect()["issues"], ["conflict skill/extra", "conflict server/extra"])
        self.link.unlink()
        self.settings.unlink()
        self.assertEqual(self.inspect()["missing"], ["mcp", "skill/extra"])

    def test_unreadable_receipts_do_not_hide_unknown_entries(self):
        self.receipts()
        (self.state / "inventory.sqlite").chmod(0o644)
        self.assertEqual(self.inspect()["issues"], ["unexpected skill/extra", "unexpected server/extra"])
