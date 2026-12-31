"""Machine-local probes, registration repair queue and read-only hygiene."""
import json
import os
from pathlib import Path
import platform
import tempfile
import unittest
from unittest.mock import patch

from tests.test_dispatcher import JOB, NODE, SAMPLE
from tools.dispatcher import observations, placement, sync, sync_local, sync_proof, worker
from tools.dispatcher.store import Store
from tools.rally_adapters import ADAPTERS


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.views = sync_proof.fixture(self.home)
        self.first = self.views["sample-a"]
        self.target = self.home / "sample-a/skills/demo"
        self.config = self.home / "sample-a/config.json"
        self.actions = {"sample-a": ["skill/demo", "mcp"]}

    def inspect(self):
        return sync_local.inspect(self.home, self.views)["sample-a"]

    def repair(self):
        return sync_local.repair(self.home, self.views, self.actions)["linked"]

    def test_repair_subset_and_idempotence(self):
        self.assertEqual(self.inspect()["missing"], ["mcp", "skill/demo"])
        self.assertEqual(self.repair(), self.actions)
        self.assertFalse(self.repair())
        self.assertFalse(self.inspect()["missing"])
        self.assertFalse(self.inspect()["issues"])
        self.assertFalse((self.home / "sample-b/config.json").exists())

    def test_multiple_roots_with_declared_nested_builtin_skills(self):
        system = self.home / "sample-a/skills/.system"
        (system / "builtin").mkdir(parents=True)
        (system / "builtin/SKILL.md").write_text("# Built-in")
        (system / ".marker").write_text("example")
        primary = self.first["skills"]
        primary["entries"][".system/builtin"] = "sample-a/skills/.system/builtin"
        primary["metadata"] = [".system/.marker"]
        self.first["skills"] = [primary, self.views["sample-b"]["skills"]]
        result = self.inspect()
        self.assertFalse(result["issues"])
        self.assertEqual(result["missing"], ["mcp", "skill/0/demo", "skill/1/demo"])
        self.actions = {"sample-a": result["missing"]}
        self.assertEqual(self.repair(), self.actions)
        self.assertFalse(self.inspect()["missing"])
        (system / "unexpected").mkdir()
        self.assertIn("unexpected skill/0/.system/unexpected", self.inspect()["issues"])

    def test_native_registry_roundtrip_and_conflict_without_leaking_values(self):
        config = {"other": "private", "servers": {"example": {"command": "example"}}}
        self.config.write_text(json.dumps(config))
        self.assertEqual(self.repair(), {"sample-a": ["skill/demo"]})
        config["servers"] = {"example": {"command": "private"}, "extra": {}}
        self.config.write_text(json.dumps(config))
        self.assertFalse(self.repair())
        report = self.inspect()
        self.assertIn("conflict server/example", report["issues"])
        self.assertIn("unexpected server/extra", report["issues"])
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(json.loads(self.config.read_text()), config)

    def test_server_name_with_spaces_roundtrips_through_registry(self):
        spec = self.first["mcp"]
        spec["names"] = ["Example Server"]
        definition = {"command": "example"}
        (self.home / spec["source"]).write_text(
            json.dumps({"servers": {"Example Server": definition}}))
        self.config.write_text(json.dumps(
            {"other": "private", "servers": {"Example Server": definition}}))
        report = self.inspect()
        self.assertFalse(report["issues"])
        self.assertEqual(report["missing"], ["skill/demo"])
        self.config.write_text(json.dumps(
            {"servers": {"Example Server": {"command": "changed"}}}))
        self.assertIn("conflict server/Example Server", self.inspect()["issues"])

    def test_undeclared_unsafe_server_names_are_not_reported_verbatim(self):
        self.config.write_text(json.dumps({"servers": {
            "example": {"command": "example"},
            "bad\nname": {"command": "example"},
            "a/b": {"command": "example"},
        }}))
        report = self.inspect()
        self.assertEqual(report["issues"].count("unexpected server/<invalid name>"), 2)
        self.assertNotIn("bad", json.dumps(report))

    def test_unsafe_declared_server_names_cannot_authorize_writes(self):
        for name in ("../outside", "a/b", "a\\b", "bad\nname", " padded", ".."):
            with self.subTest(name=name):
                self.first["mcp"]["names"] = [name]
                self.assertTrue(self.inspect()["issues"])
                self.assertFalse(self.repair())

    def test_spaces_stay_invalid_for_tables_and_skill_entries(self):
        self.first["mcp"]["table"] = "my servers"
        self.assertTrue(self.inspect()["issues"])
        self.first["mcp"]["table"] = "servers"
        self.first["skills"]["entries"] = {"demo skill": "library/demo"}
        self.assertTrue(self.inspect()["issues"])
        self.assertFalse(self.repair())

    def test_toml_and_shared_configuration(self):
        spec = self.first["mcp"]
        spec.update(source="library/servers.toml", registry="sample-a/config.toml", table="mcp_servers")
        (self.home / spec["source"]).write_text('[mcp_servers.example]\ncommand="example"\n')
        target = self.home / spec["registry"]
        target.write_text('ui="private"\n')
        self.assertIn("missing in shared registry server/example", self.inspect()["issues"])
        self.repair()
        self.assertEqual(target.read_text(), 'ui="private"\n')
        target.write_text('ui="private"\n[mcp_servers.example]\ncommand="example"\n')
        self.assertFalse(self.inspect()["issues"])

    def test_unexpected_existing_and_broken_links_are_protected(self):
        self.target.symlink_to(self.home / "nonexistent")
        extra = self.target.parent / "unknown"
        extra.mkdir()
        self.assertIn("conflict skill/demo", self.inspect()["issues"])
        self.assertIn("unexpected skill/unknown", self.inspect()["issues"])
        self.repair()
        self.assertTrue(extra.is_dir())
        self.assertEqual(os.readlink(self.target), str(self.home / "nonexistent"))

    def test_invalid_declarations_cannot_authorize_writes(self):
        for path in ("../outside", "/outside", "library/missing", "library/../library/demo"):
            self.first["skills"]["entries"]["demo"] = path
            self.assertTrue(self.inspect()["issues"])
            self.assertFalse(self.repair())
        self.first["skills"]["entries"] = {"../demo": "library/demo"}
        self.assertTrue(self.inspect()["issues"])
        self.assertFalse(self.repair())

    def test_repair_cannot_follow_retargeted_directory(self):
        self.assertTrue(self.inspect()["missing"])
        self.target.parent.rename(self.home / "other")
        self.target.parent.symlink_to(self.home / "other")
        self.assertFalse(self.repair())
        self.assertFalse((self.home / "other/demo").exists())

    def test_conflicting_harness_declarations_block_both_views(self):
        other = self.views["sample-b"]["skills"]
        other.update(directory=self.first["skills"]["directory"], entries={})
        reports = sync_local.inspect(self.home, self.views)
        self.assertTrue(all("conflicting declarations" in r["issues"] for r in reports.values()))
        self.assertFalse(self.repair())

    def test_worker_checks_machine_and_native_probe(self):
        with self.assertRaises(ValueError):
            worker.execute("sync-repair", {"worker": platform.node() + "-other"})
        with patch.object(observations, "probe", return_value={}) as probe, patch.object(
                Path, "home", return_value=self.home):
            report = worker.execute("probe", dict(sync=self.views, capabilities={"build": "make"}))
        probe.assert_called_once_with({"build": "make"})
        self.assertEqual(report["sync"]["sample-a"]["missing"], self.inspect()["missing"])

    def test_only_explicit_dependencies_need_to_be_clean(self):
        node = dict(sync=self.views, ttl=60)
        self.repair()
        self.config.unlink()
        self.config.write_text(json.dumps({"servers": {"example": {"command": "change"}}}))
        sample = dict(sync=sync_local.inspect(self.home, self.views))
        now = sample["sync"]["sample-a"]["at"]
        self.assertIn("conflict", sync.registration_warning("sample-a", node, sample, now))
        self.assertIn("missing from", sync.registration_warning("other", node, sample, now))
        self.assertIsNone(sync.registration_blocker("sample-a", node, sample, now))
        self.assertIsNone(sync.registration_blocker("other", node, sample, now))
        node["required_registrations"] = {"sample-a": ["skill/demo"]}
        self.assertIsNone(sync.registration_blocker("sample-a", node, sample, now))
        self.assertTrue(sync.registration_blocker("sample-a", node, sample, now + 100))
        node["required_registrations"] = {"sample-a": ["server/example"]}
        detail = sync.registration_blocker("sample-a", node, sample, now)
        self.assertIn("conflict", detail)
        self.assertNotIn("example", detail)
        self.assertNotIn("change", detail)

    def test_required_registration_cannot_be_inferred_from_weak_evidence(self):
        sample = dict(sync=sync_local.inspect(self.home, self.views))
        now = sample["sync"]["sample-a"]["at"]
        for policy in (None, "server/example", ["server/example"], ["skill/demo"],
                       ["skill/undeclared"], ["server/undeclared"], ["*", "server/example"]):
            with self.subTest(policy=policy):
                node = dict(sync=self.views, ttl=60, required_registrations={"sample-a": policy})
                self.assertTrue(sync.registration_blocker("sample-a", node, sample, now))
        self.repair()
        self.target.unlink()
        sample = dict(sync=sync_local.inspect(self.home, self.views))
        node = dict(sync=self.views, ttl=60, required_registrations={"sample-a": ["server/example"]})
        self.assertIsNone(sync.registration_blocker("sample-a", node, sample, now))
        sample["sync"]["sample-a"]["missing"] = ["unknown"]
        self.assertTrue(sync.registration_blocker("sample-a", node, sample, now))
        sample["sync"]["sample-a"]["missing"] = []
        sample["sync"]["sample-a"]["issues"] = ["invalid declaration, source or registration"]
        self.assertTrue(sync.registration_blocker("sample-a", node, sample, now))

    def test_required_skill_is_scoped_to_its_discovery_root(self):
        self.repair()
        self.first["skills"] = [self.first["skills"], self.views["sample-b"]["skills"]]
        sample = dict(sync=sync_local.inspect(self.home, self.views))
        now = sample["sync"]["sample-a"]["at"]
        node = dict(sync=self.views, ttl=60, required_registrations={"sample-a": ["skill/0/demo"]})
        self.assertIsNone(sync.registration_blocker("sample-a", node, sample, now))
        self.assertIn("missing", sync.registration_warning("sample-a", node, sample, now))
        node["required_registrations"]["sample-a"] = ["skill/1/demo"]
        self.assertIn("missing", sync.registration_blocker("sample-a", node, sample, now))

    def test_scripted_proof(self):
        evidence = sync_proof.rehearse()
        self.assertTrue(evidence["preserved"])
        self.assertEqual(evidence["repaired_links"], 4)
        self.assertEqual(evidence["repairs"][0]["state"], "succeeded")


class ServerNameTests(unittest.TestCase):
    def test_legitimate_display_names_are_accepted(self):
        for name in ("example", "Example Server", "example-server (prod)",
                     "café tools", "a..b", "tools@example", "v2.0 beta"):
            with self.subTest(name=name):
                self.assertEqual(sync_local.server_name(name), name)

    def test_traversal_and_unsafe_names_are_rejected(self):
        for name in ("", " padded", "padded ", ".", "..", "../outside",
                     "a/b", "a\\b", "a\nb", "a\tb", "a\x00b", "a\u202eb",
                     "a\u200bb", "x" * 129, None, 42):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    sync_local.server_name(name)

    def test_identifier_stays_a_strict_slug(self):
        self.assertEqual(sync_local.identifier("sample-harness"), "sample-harness")
        for name in ("Example Server", "café", "../outside", ""):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    sync_local.identifier(name)


class FreshnessTests(unittest.TestCase):
    def test_worker_clock_boundaries_preserve_stale_cutoff(self):
        for at in (70, 100, 102, 220):
            with self.subTest(at=at):
                self.assertTrue(sync.fresh(at, 100, 30))
        for at in (69.99, 220.01, 0, None, True, float("nan"), float("inf")):
            with self.subTest(at=at):
                self.assertFalse(sync.fresh(at, 100, 30))
        for ttl in (0, -1, None, True, float("nan"), float("inf")):
            with self.subTest(ttl=ttl):
                self.assertFalse(sync.fresh(102, 100, ttl))


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.views = sync_proof.fixture(self.home)
        self.routes = sync_proof.LocalWorker(self.home, self.views)
        self.store = Store(self.home / "queue")
        self.addCleanup(self.store.db.close)

    def test_unknown_or_stale_evidence_never_authorizes_repair(self):
        for update in (dict(at=0), dict(worker=""), dict(sync={}), dict(os="other")):
            sample = dict(self.routes.probe()["node-a"], **update)
            with patch.object(self.routes, "request") as send:
                report = sync.reconcile(self.store, self.routes, {"node-a": sample})
                self.assertEqual(report["node-a"]["state"], "unknown")
                send.assert_not_called()
        self.assertFalse(sync.history(self.store))

    def test_recover_interrupted_send_from_new_probe(self):
        before = self.routes.probe()
        real = self.routes.request

        def lost_reply(name, op, args):
            self.assertEqual(sync.history(self.store)[0]["state"], "running")
            real(name, op, args)
            raise OSError("lost reply")

        with patch.object(self.routes, "request", side_effect=lost_reply):
            self.assertEqual(sync.reconcile(self.store, self.routes, before)["node-a"]["state"], "unknown")
        reopened = Store(self.home / "queue")
        self.addCleanup(reopened.db.close)
        after = self.routes.probe()
        with patch.object(self.routes, "request") as send:
            sync.reconcile(reopened, self.routes, after)
            send.assert_not_called()
        entries = sync.history(reopened)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["outcome"], "verified after interruption")
        self.assertEqual(entries[0]["state"], "succeeded")

    def test_reply_alone_cannot_prove_repair(self):
        before = self.routes.probe()
        with patch.object(self.routes, "request", return_value={}):
            report = sync.reconcile(self.store, self.routes, before)
        self.assertEqual(report["node-a"]["state"], "failed")
        self.assertEqual(sync.history(self.store)[0]["state"], "failed")

    def test_unverified_additions_retry_only_after_cooldown_with_fresh_discovery(self):
        before = self.routes.probe()
        with patch.object(self.routes, "request", return_value={}):
            first = sync.reconcile(self.store, self.routes, before)["node-a"]
        self.assertEqual(first["state"], "failed")
        again = self.routes.probe()
        with patch.object(self.routes, "request") as send:
            retry = sync.reconcile(self.store, self.routes, again)["node-a"]
            self.assertEqual(retry["state"], "retry")
            self.assertEqual(retry["task"], first["task"])
            self.assertEqual(len(sync.history(self.store)), 1)
            with patch.object(self.store, "clock", return_value=retry["retry_at"] + 120):
                self.assertEqual(sync.reconcile(self.store, self.routes, again)["node-a"]["state"], "unknown")
            send.assert_not_called()
        with patch.object(self.store, "clock", return_value=retry["retry_at"]):
            after = sync.reconcile(self.store, self.routes, self.routes.probe())["node-a"]
        self.assertEqual(after["state"], "succeeded")
        self.assertEqual(len(sync.history(self.store)), 2)
        self.assertFalse(self.store.active())


class CapabilityAndHygieneTests(unittest.TestCase):
    def test_executable_discovery_is_live_and_never_runs_the_executable(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, PATH=temporary):
            executable = Path(temporary) / "build"
            executable.write_text("exit 1")
            self.assertFalse(observations.capabilities({"build": "build"})["build"])
            executable.chmod(0o700)
            self.assertTrue(observations.capabilities({"build": "build"})["build"])
        for bad in ("../build", "sh -c", "/bin/sh", ""):
            with self.assertRaises(ValueError):
                observations.capabilities({"build": bad})

    def test_mandatory_harness_and_extra_capabilities_must_be_fresh(self):
        harness, executable = next(iter(ADAPTERS.items()))
        job = dict(JOB, harness=harness, requires=["build"])
        node = dict(NODE, capabilities={harness: executable, "build": "build"})
        sample = dict(SAMPLE, capabilities={harness: True, "build": True})
        self.assertFalse(placement.check_capabilities(job, node, sample, 100))
        for patch_value in (dict(at=0), dict(at=221), dict(capabilities={harness: True}),
                            dict(capabilities={"build": True, harness: 1})):
            self.assertTrue(placement.check_capabilities(job, node, sample | patch_value, 100))
        self.assertTrue(placement.check_capabilities(job, NODE, sample, 100))
        for invalid in ("build", ["a", "a"], ["x y"], [None]):
            with self.assertRaises(ValueError):
                placement.validate_requires(dict(JOB, requires=invalid))

    def test_strict_registration_policy_blocks_only_affected_harness(self):
        harness, executable = next(iter(ADAPTERS.items()))
        job = dict(JOB, harness=harness)
        node = dict(NODE, capabilities={harness: executable}, sync={harness: {"sample": True}},
                    required_registrations={harness: ["*"]})
        verified = dict(at=100, declaration=sync_local.fingerprint(node["sync"][harness]), issues=[], missing=[])
        for patch_value, reason in ((dict(at=0), "stale"), (dict(declaration="changed"), "declaration"),
                                    (dict(issues=["conflict"]), "conflict"), (dict(missing=["mcp"]), "missing 1"),
                                    (dict(missing=None), "malformed"), ({}, "")):
            sample = dict(SAMPLE, capabilities={harness: True}, sync={harness: verified | patch_value})
            reasons = placement.check_capabilities(job, node, sample, 100)
            self.assertEqual(bool(reasons), bool(patch_value))
            self.assertIn(reason, " ".join(reasons))

    def test_rank_rejects_missing_discovery_with_valid_provider(self):
        harness, binary = next(iter(ADAPTERS.items()))
        job = dict(JOB, harness=harness, model="example", targets={"node-a": "example"})
        pool = dict(SAMPLE["pool"], model=job["model"], harness=harness, until=140)
        sample = dict(SAMPLE, pool=pool, capabilities={harness: True},
                      harness_versions={harness: "2.0"}, harness_latest={harness: "2.0"})
        node = dict(NODE, capabilities={harness: binary})

        def ranked():
            return placement.rank(job, {"node-a": node}, {"node-a": sample}, [], [], 100)

        self.assertEqual(ranked()[0], ["node-a"])
        node["sync"] = {harness: {"sample": True}}
        self.assertEqual(ranked()[0], ["node-a"])
        node["required_registrations"] = {harness: ["*"]}
        self.assertFalse(ranked()[0])
        self.assertIn(f"{harness} registration discovery missing", ranked()[1]["node-a"])
        sample["sync"] = {harness: dict(at=100, declaration=sync_local.fingerprint(node["sync"][harness]),
                                       issues=[], missing=[])}
        self.assertEqual(ranked()[0], ["node-a"])
        sample["capabilities"] = {}
        self.assertFalse(ranked()[0])

    def test_hygiene_reports_git_hints_without_deleting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "projects"
            (root / "sample/repo/.git").mkdir(parents=True)
            registration = root / "retained"
            registration.mkdir()
            git = (f"worktree {root}/sample/repo\0\0worktree {registration}\0prunable stale\0\0"
                   f"worktree {root}/absent\0\0")
            with patch.object(observations, "incarnations", return_value=[]), patch.object(
                    observations, "output", side_effect=["123", git]) as commands:
                report = observations.hygiene(root)
                self.assertEqual(commands.call_count, 2)
            self.assertTrue(registration.is_dir())
            self.assertEqual(report["cache_kib"], 123)
            self.assertEqual([w["disposition"] for w in report["worktrees"]], ["review", "review"])
