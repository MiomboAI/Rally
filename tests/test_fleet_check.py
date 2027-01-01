"""Exercise the actual inventory boundary, including a release missed by declared sync."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.dispatcher import (fleet_check, inventory_discovery, inventory_service, inventory_store,
                              meter, reconcile, sync_local, verify_local)


class Network:
    members = {"worker": "id1", "sender": "id2"}
    name, workers = "sender", {"worker"}

    def __init__(self, peer):
        self.peer = peer
        self.writes = []
        self.interrupt = False

    def query(self, name, message):
        body = message["body"]
        if body["action"] == "inventory-change":
            self.writes.append(body)
        reply = inventory_service.respond(self.peer, self.name, message["request"], body, message["project"])
        if self.interrupt and body["action"] == "inventory-change":
            return {"unreachable": True}
        return reply

    def gather(self, message, *, cursors):
        return {name: self.query(name, message) for name in cursors if name in self.workers}


class FleetCheckTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), PATH=""))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected process")))
        self.state = self.home / ".local/state/rally"
        self.state.mkdir(parents=True)
        self.revision = "b" * 40
        self.enterContext(patch.object(fleet_check.setup_cli, "version", return_value=self.revision))
        self.reading = self.enterContext(patch.object(meter, "configured", return_value={"harness": "sample"}))
        self.source = self.release(self.revision)
        self.cli = self.home / ".local/bin/rally"
        self.cli.parent.mkdir(parents=True)
        self.cli.symlink_to(self.source.parents[1] / "rally")
        self.root = self.home / inventory_discovery.SKILL_ROOTS["shared"]
        self.root.mkdir(parents=True)
        self.link = self.root / "rally"
        self.link.symlink_to(self.source)
        views = {"sample": dict(skills=dict(directory=str(self.root.relative_to(self.home)),
                                           entries={"rally": str(self.source.relative_to(self.home))}),
                                mcp=dict(registry="settings.json", table="servers", names=[]))}
        self.node = dict(os="Linux", ttl=60, launcher=str(self.source.parents[2] / "rally-run"),
                         sync=views, pools={"sample": "private-label"})
        self.sample = dict(at=time.time(), sync=sync_local.inspect(self.home, views))
        self.peer = SimpleNamespace(name="worker", config=dict(node=self.node, inventory_hosts=["sender"]),
                                    report=dict(samples={"worker": self.sample}), receiver_revision=self.revision,
                                    inventory_lock=threading.Lock(), wake=threading.Event())
        self.net = Network(self.peer)

    def release(self, revision, old=False):
        path = self.home / ".local/share/rally-tools/releases" / revision
        source = path / "tools/skills/rally"
        source.mkdir(parents=True)
        reference = Path(verify_local.__file__).resolve().parents[1] / "skills/rally/SKILL.md"
        (source / "SKILL.md").write_bytes(b"previous" if old else reference.read_bytes())
        for command in ("rally_run.py", "rally"):
            script = path / "tools" / command
            script.write_text("inert")
            script.chmod(0o700)
        (path / "rally-run").symlink_to("tools/rally_run.py")
        return source

    def verify(self):
        result = fleet_check.inspect(self.net, self.home)
        self.assertIn("sender", fleet_check.render(result))
        self.assertEqual(result["machines"]["sender"]["state"], "sender-verified" if self.cli.exists() else "attention")
        for hidden in (str(self.home), "private-label", "SKILL.md"):
            self.assertNotIn(hidden, json.dumps(result))
        self.assertFalse(self.net.writes)
        self.assertFalse((self.state / "inventory.sqlite").exists())
        return result["machines"]["worker"]

    def test_healthy_zero_and_clean_sync_do_not_hide_stale_external_link(self):
        self.reading.side_effect = meter.PoolUnavailable("pool exhausted", "private-label", quota={"quota_pct": 0})
        self.assertEqual(self.verify()["state"], "verified")
        other = self.home / inventory_discovery.SKILL_ROOTS["pi"] / "rally"
        other.parent.mkdir(parents=True)
        other.symlink_to(self.release("a" * 40, old=True))
        row = self.verify()
        self.assertEqual(row["state"], "attention")
        self.assertTrue(row["release_ok"])
        self.assertTrue(row["declarations"][0]["matches"])
        stale = next(r for r in row["links"] if r["harness"] == "pi")
        self.assertEqual((stale["declared"], stale["ownership"], stale["content"]), (False, "external", "differs"))
        self.assertEqual(row["meters"][0]["state"], "exhausted")

    def test_link_at_current_revision_still_reports_writable_parent_without_paths(self):
        self.root.parent.chmod(0o775)
        row = self.verify()
        self.assertEqual(row["state"], "attention")
        self.assertFalse(row["links"][0]["ok"])
        self.assertIs(row["links"][0]["unsafe_directory"], True)
        summary = fleet_check.render(dict(revision=self.revision, machines={"worker": row}))
        self.assertIn("write access", summary)
        self.assertNotIn(str(self.root), summary)
        self.root.parent.chmod(0o755)
        self.assertEqual(self.verify()["state"], "verified")

    def test_two_pi_meters_are_distinct_without_revealing_roster_or_provider_keys(self):
        self.node["pools"] = {"pi": "private-label", "pi-sensitive": "private-other"}
        self.peer.config.update(glm_pool="private-label")
        self.reading.side_effect = [dict(harness="pi"), FileNotFoundError()]
        result = fleet_check.inspect(self.net, self.home)
        worker = result["machines"]["worker"]
        self.assertEqual(worker["meters"], [dict(harness="pi", collector="glm", state="measured"),
                                            dict(harness="pi", state="missing")])
        text = fleet_check.render(result)
        self.assertIn("pi (glm-5.4) measured, other pi pool missing", text)
        for hidden in ("private-label", "private-other", "pi-sensitive"):
            self.assertNotIn(hidden, text + json.dumps(result))

    def test_native_script_must_be_an_exact_private_pin_and_never_runs(self):
        self.cli.unlink()
        script = ('#!/bin/sh\nexport PATH="$PATH:/usr/local/bin:/opt/homebrew/bin"\n'
                  'exec /opt/homebrew/bin/python3.12 -I -B "$HOME/.local/share/rally-tools/releases/'
                  + self.revision + '/tools/rally" "$@"\n')
        self.cli.write_text(script)
        self.cli.chmod(0o700)
        self.assertEqual(verify_local.cli_revision(self.home), self.revision)
        for other in (script.replace("-I", "-c"), script + "echo ignored\n",
                      script.replace(self.revision, "d"*40), script.replace("$HOME", "/tmp")):
            self.cli.write_text(other)
            self.assertIsNone(verify_local.cli_revision(self.home))
        self.cli.write_text(script)
        self.cli.chmod(0o777)
        self.assertIsNone(verify_local.cli_revision(self.home))

    def test_sender_verification_requires_protected_pins_even_on_the_expected_revision(self):
        self.assertEqual(verify_local.sender_revision(self.home), self.revision)
        self.home.chmod(0o770)
        denied = fleet_check.inspect(self.net, self.home, target="sender")
        self.assertFalse(denied["ready"])
        self.assertIn("--sender-root", fleet_check.render(denied))
        self.home.chmod(0o700)
        self.cli.unlink()
        checkout = self.home / "checkout"
        checkout.symlink_to(self.source.parents[1] / "rally")
        self.cli.symlink_to(checkout)
        self.assertIsNone(verify_local.sender_revision(self.home))
        self.cli.unlink()
        base = self.home / ".local/share/rally-tools"
        private = base / "bin/rally"
        private.parent.mkdir(mode=0o700)
        private.symlink_to(self.source.parents[1] / "rally")
        self.cli.symlink_to(private)
        self.assertIsNone(verify_local.sender_revision(self.home))
        (base / "installation.json").write_text(json.dumps(dict(product="rally", format=1)))
        self.assertEqual(verify_local.sender_revision(self.home), self.revision)
        private.parent.chmod(0o775)
        self.assertIsNone(verify_local.sender_revision(self.home))

    def test_cli_probe_and_content_independent_of_receiver(self):
        self.cli.unlink()
        self.sample["error"] = "private-label"
        (self.source / "SKILL.md").write_text("changed on disk")
        self.reading.side_effect = ValueError("provider observation stale or in the future")
        row = self.verify()
        self.assertIsNone(row["cli"])
        self.assertEqual(row["receiver"], self.revision)
        self.assertFalse(row["bundle_ok"])
        self.assertFalse(row["links"][0]["ok"])
        self.assertEqual(row["probe"], "failed")
        self.assertEqual(row["meters"][0]["state"], "stale")

    def test_alias_leaving_home_and_missing_declaration_are_never_verified(self):
        self.link.unlink()
        self.link.symlink_to(self.home.parent)
        row = self.verify()
        self.assertFalse(row["links"][0]["ok"])
        self.assertFalse(row["declarations"][0]["matches"])
        self.link.unlink()
        self.assertEqual(self.verify()["links"][0]["content"], "missing")

    def test_verification_only_never_authorizes_inventory_or_writes(self):
        self.peer.config.update(inventory_hosts=[], verify_hosts=["sender"])
        self.assertEqual(self.verify()["state"], "verified")
        for operation in (dict(action="inventory"), dict(action="inventory", pressure=1),
                          dict(action="inventory", reconcile=1), dict(action="inventory", verify=True),
                          dict(action="inventory", verify=1.0), dict(action="inventory", verify=1, admin=True),
                          dict(action="inventory-change", selection={}),
                          dict(action="inventory-change", verify=1)):
            with self.subTest(operation=operation):
                response = inventory_service.respond(self.peer, "sender", "k", operation, "")
                self.assertEqual(set(response), {"inventory_error", "destination", "request"})
        for source, project in (("sender", "limited"), ("other", "")):
            response = inventory_service.respond(self.peer, source, "k", dict(action="inventory", verify=1), project)
            self.assertIn("inventory_error", response)
        self.assertFalse(self.peer.wake.is_set())
        self.assertFalse((self.state / "inventory.sqlite").exists())
        self.peer.config["verify_hosts"] = "sender"
        self.assertEqual(self.verify()["state"], "denied-or-unsupported")

    def test_worker_scope_is_explicit_and_never_attests_to_a_sender(self):
        self.net.name = "worker"
        self.peer.config.update(inventory_hosts=[], verify_hosts=["worker"])
        result = fleet_check.inspect(self.net, self.home, workers=True)
        self.assertEqual(list(result["machines"]), ["worker"])
        self.assertTrue(result["ready"])
        self.assertEqual(result["scope"], "workers")
        self.assertIn("Worker check only", fleet_check.render(result))
        full = fleet_check.inspect(self.net, self.home)
        self.assertFalse(full["ready"])
        self.assertEqual(full["unchecked"], ["sender"])
        self.assertIn("verify --target sender", fleet_check.render(full))
        self.peer.config["verify_hosts"] = []
        self.assertFalse(fleet_check.inspect(self.net, self.home, workers=True)["ready"])
        self.net.workers = set()
        with self.assertRaisesRegex(ValueError, "no workers"):
            fleet_check.inspect(self.net, self.home, workers=True)

    def test_verify_roster_validation(self):
        from tools.dispatcher import mesh
        for readers in ("sender", ["unknown"], ["sender", "sender"], [None], 1):
            with self.assertRaisesRegex(ValueError, "verify_hosts"):
                mesh.validate_registry(dict(members=self.net.members, verify_hosts=readers))
        mesh.validate_registry(dict(members=self.net.members, verify_hosts=["sender"]))

    def test_unauthorized_unknown_and_unreachable_are_distinct(self):
        self.peer.config["inventory_hosts"] = []
        self.assertEqual(self.verify()["state"], "denied-or-unsupported")
        with patch.object(self.net, "query", return_value=dict(destination="worker")):
            self.assertEqual(self.verify()["state"], "unconfirmed")
        with patch.object(self.net, "query", return_value=dict(unreachable=True)):
            self.assertEqual(self.verify()["state"], "unreachable")
        with self.assertRaises(ValueError):
            fleet_check.inspect(self.net, self.home, target="absent")
        self.net.name = "worker"
        self.assertEqual(fleet_check.inspect(self.net, self.home)["unchecked"], ["sender"])

    def stage(self, version):
        base = self.home / ".local/share/rally-library" / str(version)
        skill = base / "reader"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("private source")
        harness, (registry, table) = next((h, r) for h, r in inventory_discovery.MCP_ROOTS.items()
                                          if r[0].endswith(".json"))
        self.registry = self.home / registry
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        definitions = base / "servers.json"
        definitions.write_text(json.dumps({table: {"reader": {"command": "private-command-" + str(version)}}}))
        self.entries = [dict(kind="skill", name="reader", harness="shared", source=str(skill.relative_to(self.home))),
                        dict(kind="mcp", name="reader", harness=harness, source=str(definitions.relative_to(self.home)))]
        (self.state / "inventory-catalog.json").write_text(json.dumps(self.entries))

    def install(self):
        self.enterContext(patch.object(reconcile, "sys", SimpleNamespace(platform="linux")))
        self.enterContext(patch.object(reconcile.catalog, "sys", SimpleNamespace(platform="linux")))
        self.stage(1)
        rows = inventory_service.read(self.home, self.node, {})["rows"]
        for index, entry in enumerate(self.entries):
            row = next(r for r in rows if reconcile.catalog.identity(r) == reconcile.catalog.identity(entry))
            selection = {k: row[k] for k in ("kind", "harness", "name", "token")}
            body = dict(action="inventory-change", selection=dict(selection, action="install"))
            self.assertTrue(inventory_service.respond(self.peer, "sender", str(index), body, "")["result"]["ok"])
        self.stage(2)

    def preview(self):
        reply = reconcile.run(self.net, target="worker")
        self.assertIn("worker", reconcile.render(reply))
        for hidden in (str(self.home), "token", "private-command", "source"):
            self.assertNotIn(hidden, json.dumps(reply))
        return reply["machines"]["worker"]

    def test_index_dry_run_apply_reread_idempotency(self):
        self.stage(0)
        self.assertFalse(self.preview()["updates"])
        self.assertFalse((self.state / "inventory.sqlite").exists())
        self.install()
        preview = self.preview()
        self.assertEqual(len(preview["updates"]), 2)
        self.assertFalse(self.net.writes)
        with self.assertRaises(ValueError):
            reconcile.run(self.net, apply=preview["plan"])
        done = reconcile.run(self.net, target="worker", apply=preview["plan"])
        self.assertEqual(done["machines"]["worker"]["state"], "verified")
        self.assertEqual(len(self.net.writes), 2)
        self.assertTrue(all(b["selection"]["action"] == "update" for b in self.net.writes))
        self.assertIn("private-command-2", self.registry.read_text())
        self.assertEqual((self.root / "reader").resolve().parent.name, "2")
        self.assertFalse(self.preview()["updates"])
        self.assertEqual(len(inventory_store.owners(self.home)), 2)

    def test_changed_link_protected_system_and_overlapping_source(self):
        self.install()
        old = self.preview()["plan"]
        (self.root / "reader").unlink()
        (self.root / "reader").symlink_to(self.source)
        with self.assertRaises(ValueError):
            reconcile.run(self.net, target="worker", apply=old)
        self.assertFalse(self.net.writes)
        self.node["os"] = "Darwin"
        self.assertEqual(self.preview()["state"], "protected")
        self.assertFalse(self.preview()["updates"])
        self.node["os"] = "Linux"
        self.node["sync"]["sample"]["skills"]["entries"]["reader"] = self.entries[0]["source"]
        self.assertTrue(any(r["owner"] == "overlap" for r in self.preview()["review"]))

    def test_ambiguous_write_stops_and_rereads(self):
        self.install()
        plan = self.preview()["plan"]
        self.net.interrupt = True
        result = reconcile.run(self.net, target="worker", apply=plan)
        self.assertFalse(result["ready"])
        self.assertEqual(len(self.net.writes), 1)
        self.assertEqual(len(self.preview()["updates"]), 1)
