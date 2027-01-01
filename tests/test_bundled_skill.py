"""Release changes in disposable, isolated user homes."""
from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.dispatcher import bundled_skill, inventory_links, inventory_store, sync_local


class BundledSkillFixture(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.home / ".local/state/rally"
        self.state.mkdir(parents=True)
        self.skills = self.home / ".agents/skills"
        self.skills.mkdir(parents=True)
        self.link = self.skills / "rally"
        self.first = self.release("a")
        self.second = self.release("b")
        self.launcher = self.second.parents[2] / "rally-run"
        self.views = {"sample": dict(
            skills=dict(directory=".agents/skills", entries={"rally": str(self.first.relative_to(self.home))}),
            mcp=dict(registry="settings.json", table="servers", names=[]))}
        self.node = dict(role="worker", os="Linux", launcher=str(self.launcher), sync=self.views)
        self.enterContext(patch.object(bundled_skill.platform, "system", return_value="Linux"))

    def release(self, char):
        base = self.home / ".local/share/rally-tools/releases" / (char * 40)
        source = base / "tools/skills/rally"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("# Example\n")
        (base / "tools/rally_run.py").write_text("# Inert fixture\n")
        (base / "tools/rally_run.py").chmod(0o700)
        (base / "rally-run").symlink_to("tools/rally_run.py")
        return source

    def record(self):
        op = dict(harness="shared", kind="skill", name="rally", action="install")
        with sync_local.directory(self.home, Path(".agents/skills")) as fd:
            digest, _ = inventory_links.inspect_link(fd, "rally")
        inventory_store.record(self.home, "fixture", "example", op,
                               lambda: (".agents/skills", "rally", digest, "Registered."))


class BundledSkillTests(BundledSkillFixture):
    def test_periodic_recovery_needs_matching_pins_roster_and_receipt(self):
        base = self.home / ".local/share/rally-tools"
        command = base / "bin/rally"
        command.parent.mkdir()
        current = self.launcher.parent
        (current / "tools/rally").touch(mode=0o700)
        command.symlink_to(current / "tools/rally")
        self.link.symlink_to(self.first)
        path = self.state / "config.json"
        config = dict(node=self.node)
        path.write_text(json.dumps(config))
        # No ownership receipt. The startup routine only updates the runtime view.
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)

        def retry():
            return bundled_skill.maintain(self.home, path, config, current.name)

        self.assertEqual(retry(), dict(state="checked", updated=0))
        self.record()
        fd = os.open(base, os.O_DIRECTORY | os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.assertEqual(retry()["state"], "upgrade_in_progress")
        finally:
            os.close(fd)
        old = path.read_text()
        path.write_text(json.dumps(dict(config, interval=30)))
        self.assertEqual(retry()["state"], "roster_changed")
        path.write_text(old)
        self.assertEqual(bundled_skill.maintain(self.home, path, config, "c"*40)["state"], "release_mismatch")
        with patch.object(bundled_skill.platform, "system", return_value="Darwin"):
            self.assertFalse(retry())
        self.assertEqual(self.link.readlink(), self.first)
        self.assertEqual(retry(), dict(state="checked", updated=1))
        self.assertEqual(retry(), dict(state="checked", updated=0))
        self.assertEqual(self.link.readlink(), self.second)
        self.assertEqual(path.read_text(), old)

    def test_advanced_link_and_old_declaration_reconcile_without_persistent_changes(self):
        original = deepcopy(self.views)
        self.link.symlink_to(self.second)
        before = self.link.lstat().st_ino
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.views, original)
        self.assertEqual(sync_local.inspect(self.home, self.node["sync"])["sample"]["issues"], [])
        self.assertEqual(self.link.lstat().st_ino, before)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_repaired_link_preserves_ownership_through_upgrade_and_rollback(self):
        self.assertTrue(sync_local.repair(self.home, self.views, {"sample": ["skill/rally"]})["linked"])
        self.assertEqual(self.link.readlink(), self.first)
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 1)
        self.assertEqual(self.link.readlink(), self.second)
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.node["launcher"] = str(self.first.parents[2] / "rally-run")
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 1)
        self.assertEqual(self.link.readlink(), self.first)
        self.assertEqual(len(inventory_store.history(self.home)), 3)
        self.assertTrue(all(change["ok"] for change in inventory_store.history(self.home)))

    def test_external_link_and_recreated_link_are_never_adopted(self):
        self.link.symlink_to(self.first)
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.link.readlink(), self.first)
        self.assertIn("conflict skill/rally", sync_local.inspect(self.home, self.node["sync"])["sample"]["issues"])
        self.record()
        self.link.rename(self.home / "previous")
        self.link.symlink_to(self.first)
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.link.readlink(), self.first)

    def test_untrusted_destination_or_marker_prevents_writes(self):
        self.link.symlink_to(self.first)
        self.record()
        self.skills.chmod(0o775)
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.skills.chmod(0o700)
        self.launcher.chmod(0o775)
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.launcher.chmod(0o700)
        marker = self.second / "SKILL.md"
        marker.unlink()
        marker.symlink_to(self.first / "SKILL.md")
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.link.readlink(), self.first)

    def test_unchanged_leaf_does_not_hide_writable_parent_even_after_preview(self):
        self.link.symlink_to(self.first)
        self.record()
        owned = inventory_store.owners(self.home)[(".agents/skills", "rally")]
        item = dict(kind="skill", name="rally", target=".agents/skills",
                    source=str(self.second.relative_to(self.home)))
        preview = inventory_links.describe(self.home, item, owned)
        self.skills.parent.chmod(0o775)
        with patch.object(inventory_links, "describe", return_value=preview):
            with self.assertRaises(sync_local.UntrustedDirectory):
                inventory_links.apply(self.home, item, owned, "update", preview["token"])
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.link.readlink(), self.first)
        self.assertEqual(self.skills.parent.stat().st_mode & 0o777, 0o775)
        self.assertEqual(len(inventory_store.history(self.home)), 1)

    def test_redirected_destination_is_never_followed(self):
        self.link.symlink_to(self.first)
        self.record()
        elsewhere = self.home / "elsewhere"
        self.skills.rename(elsewhere)
        self.skills.symlink_to(elsewhere)
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.link.readlink(), self.first)

    def test_staged_override_or_unreadable_catalog_prevents_replacement(self):
        self.link.symlink_to(self.first)
        self.record()
        catalog = self.state / "inventory-catalog.json"
        item = dict(kind="skill", name="rally", harness="shared",
                    source=".local/share/rally-library/skills/rally")
        for content in (json.dumps([item]), "{invalid"):
            catalog.write_text(content)
            self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
            self.assertEqual(self.link.readlink(), self.first)

    def test_optional_link_on_protected_system_never_replaced(self):
        self.link.symlink_to(self.first)
        self.record()
        for change in [dict(os="Darwin"), dict(role="probe"), dict(launcher="/other/rally-run")]:
            self.assertEqual(bundled_skill.reconcile(self.home, self.node | change), 0)
        with patch.object(bundled_skill.platform, "system", return_value="Darwin"):
            self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.link.readlink(), self.first)

    def test_broken_state_or_custom_library_preserved(self):
        source = self.home / "library/rally"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("Custom")
        self.views["sample"]["skills"]["entries"]["rally"] = "library/rally"
        self.link.symlink_to(source)
        self.record()
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(self.node["sync"], self.views)
        (self.state / "inventory.sqlite").write_bytes(b"invalid")
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        self.assertEqual(bundled_skill.reconcile(self.home, dict(self.node, sync=None)), 0)
        self.assertEqual(bundled_skill.reconcile(self.home, dict(self.node, sync={"sample": None})), 0)
        self.assertEqual(self.link.readlink(), source)
