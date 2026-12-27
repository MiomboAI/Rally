"""Exercise worker inventory requests against a private, disposable library."""
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.dispatcher import inventory_catalog as catalog, inventory_discovery as discovery
from tools.dispatcher import inventory_service as service, inventory_store as store


class InventoryServiceTests(unittest.TestCase):
    def setUp(self):
        # Fixture libraries and registries are private even with a shared default mask.
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True, mode=0o700)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), PATH=str(self.bin)))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected process")))
        self.platform = SimpleNamespace(platform="linux")
        self.enterContext(patch.object(catalog, "sys", self.platform))
        self.node = {"os": "Linux"}
        self.peer = SimpleNamespace(name="worker", config=dict(node=self.node, inventory_hosts=["ui"]),
                                    report={}, inventory_lock=threading.Lock(), wake=threading.Event())
        self.catalog = self.home / ".local/state/rally/inventory-catalog.json"
        self.database = self.catalog.with_name("inventory.sqlite")
        self.harness, (registry, self.table) = next(
            (h, spec) for h, spec in discovery.MCP_ROOTS.items() if spec[0].endswith(".json"))
        self.registry = self.home / registry
        self.registry.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.skill = self.home / discovery.SKILL_ROOTS["shared"] / "reader"
        self.skill.parent.mkdir(parents=True, mode=0o700)
        self.tool = self.bin / "sample-tool"
        self.source = self.home / ".local/share/rally-library/servers.json"
        self.server = {"command": "private-command", "env": {"EXAMPLE": "private-setting"}}
        self.write(self.source, json.dumps({self.table: {"example": self.server}}))
        self.stage("1")

    def write(self, path, text, mode=0o600):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(text)
        path.chmod(mode)

    def stage(self, version):
        root = ".local/share/rally-library/v" + version
        self.write(self.home / root / "reader/SKILL.md", "private-skill")
        self.write(self.home / root / self.tool.name, "private-executable", 0o700)
        self.entries = [
            dict(kind="skill", harness="shared", name="reader", source=root + "/reader", version=version),
            dict(kind="capability", name=self.tool.name, source=root + "/" + self.tool.name, version=version),
            dict(kind="mcp", harness=self.harness, name="example", source=str(self.source.relative_to(self.home))),
        ]
        self.write(self.catalog, json.dumps(self.entries))

    def snapshot(self):
        reply = service.respond(self.peer, "ui", "read", {"action": "inventory"}, "")
        self.assertEqual(reply["request"], "read")
        self.assertEqual(reply["destination"], self.peer.name)
        self.assertFalse(reply["inventory"]["problem"])
        for hidden in (str(self.home), "rally-library", "private-", "SKILL.md"):
            self.assertNotIn(hidden, json.dumps(reply))
            if self.database.exists():
                self.assertNotIn(hidden.encode(), self.database.read_bytes())
        return reply["inventory"]

    def row(self, kind):
        rows = [row for row in self.snapshot()["rows"] if row["kind"] == kind
                and (kind != "capability" or row["name"] == self.tool.name)]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def select(self, kind, action="install"):
        row = self.row(kind)
        self.assertIn(action, row["actions"])
        return dict(kind=kind, name=row["name"], harness=row["harness"], action=action, token=row["token"])

    def submit(self, key, selection, *, ok=True):
        self.peer.wake.clear()
        body = dict(action="inventory-change", selection=selection)
        reply = service.respond(self.peer, "ui", key, body, "")
        self.assertEqual(reply["result"]["ok"], ok, reply)
        self.assertEqual(self.peer.wake.is_set(), ok)
        return reply["result"]

    def test_declared_local_source_can_be_added_to_a_different_harness(self):
        self.catalog.unlink()
        root = dict(directory="sample/skills", entries={"reader": self.entries[0]["source"]})
        self.node["sync"] = {"sample": dict(skills=root, mcp=dict(registry="sample/config.json",
                                                                  table="servers", names=[]))}
        for action in ("install", "uninstall"):
            rows = self.snapshot()["rows"]
            row = next(r for r in rows if r["kind"] == "skill" and r["harness"] == "shared")
            self.assertEqual(row["actions"], [action])
            self.submit(action, dict(kind="skill", name="reader", harness="shared",
                                     action=action, token=row["token"]))
        self.assertFalse(self.skill.is_symlink())
        self.assertTrue((self.home / self.entries[0]["source"] / "SKILL.md").exists())

    def test_skill_and_executable_lifecycle(self):
        links = {"skill": self.skill, "capability": self.tool}
        for kind, path in links.items():
            self.submit("add-" + kind, self.select(kind))
            self.assertTrue(path.is_symlink())
            self.assertEqual(self.row(kind)["version"], "1")
        self.assertEqual(len(store.owners(self.home)), 2)
        self.assertEqual(self.database.stat().st_mode & 0o777, 0o600)
        self.stage("2")
        for kind, path in links.items():
            old = path.resolve()
            self.assertEqual(self.row(kind)["state"], "update")
            self.submit("update-" + kind, self.select(kind, "update"))
            self.assertEqual(path.resolve(), old.parent.parent / "v2" / path.name)
            self.assertEqual(self.row(kind)["version"], "2")
            self.submit("remove-" + kind, self.select(kind, "uninstall"))
            self.assertFalse(path.is_symlink())
            self.assertTrue(old.exists())
            self.assertEqual(self.row(kind)["actions"], ["install"])
        self.assertEqual(store.owners(self.home), {})
        self.assertEqual(len(self.snapshot()["changes"]), 6)

    def test_mcp_update_remove_and_private_state(self):
        initial = {"unrelated": "private-setting"}
        self.write(self.registry, json.dumps(initial))
        self.submit("add", self.select("mcp"))
        self.assertEqual(json.loads(self.registry.read_text())[self.table]["example"], self.server)
        self.assertEqual(self.row("mcp")["state"], "registered")
        self.server["args"] = ["private-option"]
        self.write(self.source, json.dumps({self.table: {"example": self.server}}))
        self.submit("update", self.select("mcp", "update"))
        self.assertEqual(json.loads(self.registry.read_text())[self.table]["example"], self.server)
        self.submit("remove", self.select("mcp", "uninstall"))
        self.assertEqual(json.loads(self.registry.read_text()), dict(initial, **{self.table: {}}))
        self.assertFalse(store.owners(self.home))
        self.assertEqual([r["action"] for r in self.snapshot()["changes"]], ["uninstall", "update", "install"])

    def test_replay_cannot_reinstall_removed_skill_or_reuse_id(self):
        selection = self.select("skill")
        receipt = self.submit("same", selection)
        remove = self.select("skill", "uninstall")
        with self.assertRaises(ValueError):
            self.submit("same", remove)
        self.submit("remove", remove)
        self.assertEqual(self.submit("same", selection), receipt)
        self.assertFalse(self.skill.is_symlink())
        self.assertEqual(len(self.snapshot()["changes"]), 2)

    def test_interrupted_change_remains_claimed(self):
        selection = self.select("skill")
        with patch.object(catalog, "change", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.submit("claimed", selection)
        self.assertEqual(self.submit("claimed", selection, ok=False)["note"], store.UNKNOWN)
        self.assertFalse(self.skill.is_symlink())
        self.assertFalse(store.owners(self.home))

    def test_selection_invalidated_by_source_revision_and_external_edit(self):
        stale = self.select("capability")
        self.stage("2")
        self.submit("stale", stale, ok=False)
        self.assertFalse(self.tool.is_symlink())
        self.submit("fresh", self.select("capability"))
        remove = self.select("capability", "uninstall")
        self.tool.unlink()
        self.write(self.tool, "private-manual")
        self.submit("changed", remove, ok=False)
        self.assertFalse(self.row("capability").get("actions"))
        self.assertEqual(self.tool.read_text(), "private-manual")

    def test_identical_unowned_entries_cannot_be_adopted(self):
        skill, server = self.select("skill"), self.select("mcp")
        self.skill.symlink_to(self.home / self.entries[0]["source"])
        self.write(self.registry, self.source.read_text())
        for selection in (skill, server):
            kind = selection["kind"]
            self.assertFalse(self.row(kind).get("actions"))
            self.submit("external-" + kind, selection, ok=False)
        self.assertTrue(self.skill.is_symlink())
        self.assertEqual(self.registry.read_text(), self.source.read_text())
        self.assertFalse(store.owners(self.home))

    def test_baseline_entries_cannot_be_changed_with_earlier_tickets(self):
        skill, server = self.select("skill"), self.select("mcp")
        root = dict(directory=discovery.SKILL_ROOTS["shared"], entries={"reader": self.entries[0]["source"]})
        spec = dict(registry=str(self.registry.relative_to(self.home)), table=self.table,
                    names=["example"], source=self.entries[2]["source"])
        self.node["sync"] = {"shared": dict(skills=[root], mcp=spec)}
        for selection in (skill, server):
            kind = selection["kind"]
            self.assertFalse(self.row(kind).get("actions"))
            self.submit("baseline-" + kind, selection, ok=False)
        self.assertFalse(self.skill.is_symlink())
        self.assertFalse(self.registry.exists())

    def test_existing_command_on_path_takes_precedence(self):
        selection = self.select("capability")
        external = self.home / "other" / self.tool.name
        self.write(external, "private-external", 0o700)
        with patch.dict(os.environ, PATH=os.pathsep.join(map(str, (self.bin, external.parent)))):
            self.assertFalse(self.row("capability").get("actions"))
            self.submit("shadow", selection, ok=False)
        self.assertFalse(self.tool.is_symlink())
        self.assertEqual(external.read_text(), "private-external")

    def test_protected_machine_only_adds_missing_skills(self):
        tool, server = self.select("capability"), self.select("mcp")
        self.node["os"] = "Darwin"
        for selection in (tool, server):
            kind = selection["kind"]
            self.assertFalse(self.row(kind).get("actions"))
            self.submit(kind, selection, ok=False)
        self.submit("add", self.select("skill"))
        self.assertFalse(self.row("skill").get("actions"))
        self.node["os"] = "Linux"
        remove = self.select("skill", "uninstall")
        self.platform.platform = "darwin"
        self.submit("remove", remove, ok=False)
        self.stage("2")
        self.assertFalse(self.row("skill").get("actions"))
        self.assertIn("v1", self.skill.resolve().parts)
        self.assertFalse(self.registry.exists())
        self.assertFalse(self.tool.is_symlink())

    def test_dashboard_scope_and_payload_boundaries(self):
        body = dict(action="inventory-change", selection=self.select("skill"))
        for caller, project in (("other", ""), ("ui", "example")):
            for request in (body, {"action": "inventory"}):
                reply = service.respond(self.peer, caller, "test", request, project)
                self.assertIn("inventory_error", reply)
                self.assertNotIn("inventory", reply)
        for extra in (dict(source="alternate"), dict(name="../reader"), dict(token="bad")):
            with self.assertRaises(ValueError):
                self.submit("invalid", dict(body["selection"], **extra))
        self.assertFalse(self.database.exists())
        self.assertFalse(self.skill.is_symlink())

    def test_unsafe_or_duplicate_catalog_disables_changes(self):
        pending = self.select("skill")
        self.catalog.chmod(0o644)
        for key in ("public", "duplicate", "outside"):
            if key == "duplicate":
                self.write(self.catalog, json.dumps(self.entries * 2))
            elif key == "outside":
                self.write(self.catalog, json.dumps([dict(self.entries[0], source="other/reader")]))
            result = service.read(self.home, self.node, {})
            self.assertTrue(result["problem"])
            self.assertFalse(any(r.get("actions") for r in result["rows"]))
            self.submit(key, pending, ok=False)
        self.assertFalse(self.skill.is_symlink())
