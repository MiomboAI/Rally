"""Local owner previews and checked adoption in private fixture homes."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.test_bundled_skill import BundledSkillFixture
from tools.dispatcher import (bundled_skill, dashboard_inventory, inventory_service, inventory_store,
                               refresh, repair, skill_repair, verify_local)


class SkillRepair(BundledSkillFixture):
    def setUp(self):
        super().setUp()
        self.path = self.state / "config.json"
        self.identity = ("node-a", self.node, "sample")
        self.enterContext(patch.object(repair, "owner", return_value=self.identity))
        self.private = self.enterContext(patch.object(skill_repair, "_private_group", return_value=True))
        self.link.symlink_to(self.first)
        self.cli = self.home / ".local/bin/rally"
        self.cli.parent.mkdir()
        command = self.launcher.parent / "tools/rally"
        command.write_text("# sample\n")
        command.chmod(0o700)
        self.cli.symlink_to(command)

    def check(self, **options):
        return repair.execute(self.home, self.path, kind="skills", **options)

    def test_explicit_adoption_with_no_install_and_future_upgrade(self):
        before = self.link.lstat()
        preview = self.check()
        self.assertEqual(preview, self.check())
        self.assertEqual(preview["changes"][0]["action"], "adopt")
        self.assertIn("shared", repair.render(preview))
        self.assertEqual(before.st_ino, self.link.lstat().st_ino)
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertNotIn(str(self.home), json.dumps(preview))
        result = self.check(apply=preview["plan"])
        self.assertEqual(result["changes"][0]["result"], "registered")
        self.assertEqual(self.link.readlink(), self.second)
        self.assertEqual(inventory_store.history(self.home)[0]["action"], "adopt")
        self.assertIsNone(self.check()["plan"])
        with self.assertRaises(ValueError):
            self.check(apply=preview["plan"])
        third = self.release("c")
        self.node["launcher"] = str(third.parents[2] / "rally-run")
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 1)
        self.assertEqual(self.link.readlink(), third)

    def test_adopt_same_release_unchanged_link_and_recover_changed_receipt(self):
        self.record()
        self.link.rename(self.home / "prior")
        self.link.symlink_to(self.second)
        old = self.link.lstat().st_ino
        self.assertEqual(bundled_skill.reconcile(self.home, self.node), 0)
        plan = self.check(selected=["shared"])["plan"]
        self.check(selected=["shared"], apply=plan)
        self.assertEqual(old, self.link.lstat().st_ino)
        self.assertEqual(inventory_store.history(self.home)[0]["action"], "adopt")
        self.assertIsNone(self.check()["plan"])

    def test_permission_change_needs_explicit_preview_and_leaves_other_bits_and_files_intact(self):
        self.skills.parent.chmod(0o775)
        self.skills.chmod(0o770)
        other = self.skills / "other"
        other.write_text("existing")
        other.chmod(0o664)
        normal = self.check(selected=["shared"])
        self.assertIsNone(normal["plan"])
        self.assertIn("--secure-directories", repair.render(normal))
        mode = lambda path: path.stat().st_mode & 0o777
        args = dict(selected=["shared"], secure_directories=True)
        preview = self.check(**args)
        self.assertEqual([d["path"] for d in preview["changes"][0]["directories"]], [".agents", ".agents/skills"])
        self.assertEqual(mode(self.skills.parent), 0o775)
        self.assertEqual(mode(self.skills), 0o770)
        with self.assertRaises(ValueError):
            self.check(selected=["shared"], apply=preview["plan"])
        self.assertEqual(mode(self.skills), 0o770)
        self.path.write_text("{}")
        with refresh.locked(self.state), refresh.locked(self.state, roster=self.path.name):
            reply = self.check(**args, apply=preview["plan"])
        self.assertNotIn("error", reply)
        self.assertEqual((mode(self.skills.parent), mode(self.skills), mode(other)), (0o755, 0o750, 0o664))
        self.assertEqual(other.read_text(), "existing")
        self.assertEqual(self.link.readlink(), self.second)

    def test_private_group_membership_acls_and_special_permissions_fail_closed(self):
        self.skills.chmod(0o775)
        self.private.return_value = False
        self.assertIsNone(self.check(secure_directories=True)["plan"])
        self.private.return_value = True
        plan = self.check(secure_directories=True)["plan"]
        self.private.return_value = False
        with self.assertRaises(ValueError):
            self.check(secure_directories=True, apply=plan)
        self.private.return_value = True
        with patch.object(os, "listxattr", return_value=["system.posix_acl_access"]):
            self.assertIsNone(self.check(secure_directories=True)["plan"])
        for mode in (0o777, 0o2775, 0o1775):
            self.skills.chmod(mode)
            self.assertIsNone(self.check(secure_directories=True)["plan"])
            self.assertEqual(self.skills.stat().st_mode & 0o7777, mode)
        self.assertEqual(self.link.readlink(), self.first)
        self.assertFalse(inventory_store.history(self.home))

    def test_unsafe_or_nonstandard_entries_and_overrides_are_never_taken_over(self):
        self.skills.chmod(0o775)
        self.link.rename(self.home / "old")
        custom = self.home / "custom"
        custom.mkdir()
        (custom / "SKILL.md").write_bytes((self.second / "SKILL.md").read_bytes())
        for dest in (custom, self.home / "old", self.home / "missing", Path("../../custom")):
            self.link.symlink_to(dest)
            self.assertIsNone(self.check(secure_directories=True)["plan"])
            self.link.unlink()
        self.link.write_text("user data")
        self.assertIsNone(self.check(secure_directories=True)["plan"])
        self.link.unlink()
        self.link.symlink_to(self.first)
        self.views["sample"]["skills"]["entries"]["rally"] = "custom"
        self.assertIsNone(self.check(secure_directories=True)["plan"])
        self.node["sync"] = {}
        catalog = self.state / "inventory-catalog.json"
        item = dict(kind="skill", harness="shared", name="rally", source=".local/share/rally-library/custom")
        for text in ("{", json.dumps([item])):
            catalog.write_text(text)
            self.assertIsNone(self.check(secure_directories=True)["plan"])
        self.assertEqual(self.skills.stat().st_mode & 0o777, 0o775)

    def test_mismatched_content_or_unverified_releases(self):
        file = self.first / "SKILL.md"
        original = file.read_bytes()
        file.write_text("changed")
        self.assertIsNone(self.check()["plan"])
        file.write_bytes(original)
        extra = self.first / "tool"
        extra.touch()
        self.assertIsNone(self.check()["plan"])
        extra.unlink()
        with patch.object(verify_local, "cli_revision", return_value="f" * 40):
            self.assertIsNone(self.check()["plan"])
        self.assertTrue(self.check()["plan"])
        os.link(file, self.home / "other")
        self.assertIsNone(self.check()["plan"])
        self.assertFalse(inventory_store.history(self.home))

    def test_redirected_directory_recreated_link_and_wrong_selection_invalidate_plan(self):
        plan = self.check()["plan"]
        with self.assertRaises(ValueError):
            self.check(apply=plan, selected=["shared"])
        self.link.rename(self.home / "prior")
        self.link.symlink_to(self.first)
        with self.assertRaises(ValueError):
            self.check(apply=plan)
        self.skills.rename(self.home / "elsewhere")
        self.skills.symlink_to(self.home / "elsewhere")
        self.assertIsNone(self.check(secure_directories=True)["plan"])
        self.assertEqual(self.link.readlink(), self.first)
        self.assertFalse(inventory_store.history(self.home))

    def test_late_change_inside_receipt_is_rechecked_before_any_mutation(self):
        self.skills.chmod(0o775)
        plan = self.check(secure_directories=True)["plan"]
        original = inventory_store.record

        def replace(*args):
            self.link.rename(self.home / "original")
            self.link.symlink_to(self.home / "custom")
            return original(*args)

        with patch.object(inventory_store, "record", side_effect=replace):
            reply = self.check(secure_directories=True, apply=plan)
        self.assertIn("error", reply)
        self.assertEqual(self.skills.stat().st_mode & 0o777, 0o775)
        self.assertEqual(self.link.readlink(), self.home / "custom")
        self.assertEqual(inventory_store.owners(self.home), {})
        self.assertFalse(inventory_store.history(self.home)[0]["ok"])

    def test_incomplete_explicit_selection_blocks_whole_batch(self):
        value = self.check(selected=["shared", "pi"])
        self.assertIsNone(value["plan"])
        self.assertEqual(value["skipped"][0]["id"], "pi")
        self.assertEqual(self.link.readlink(), self.first)

    def test_read_only_history_support_does_not_grant_browser_write_access(self):
        result = self.check(apply=self.check()["plan"])
        self.assertNotIn("error", result)
        self.skills.chmod(0o775)
        p = self.check(secure_directories=True)["plan"]
        self.assertTrue(p)
        self.check(secure_directories=True, apply=p)
        data = dict(inventory=dict(os="Linux", at=10, rows=[], changes=inventory_store.history(self.home)))
        views = SimpleNamespace(config={}, wait=25)
        with patch.object(dashboard_inventory.dashboard_activity, "ReadMesh") as net, \
                patch.object(dashboard_inventory, "_call", return_value=data):
            net.return_value.workers = ["node-a"]
            snapshot = dashboard_inventory.snapshot(views, True)
            net.assert_called_once_with({}, 25)
        self.assertEqual(snapshot["unavailable"], {})
        self.assertEqual({r["action"] for r in snapshot["changes"]}, {"adopt", "secure"})
        for action in ("adopt", "secure", "repair"):
            operation = dict(kind="skill", name="rally", harness="shared", action=action, token="a" * 64)
            with self.assertRaises(ValueError):
                inventory_service.validate(operation)
            self.assertNotIn(action, dashboard_inventory._metadata(operation | dict(actions=[action]), True)["actions"])
