"""First run with an isolated, simulated device map. No agent or peer launches."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.conformance_fixture import deployment
from tools.dispatcher import doctor, mesh, onboarding, orders, placement


def device(name, identity):
    return dict(ID=identity, DNSName=name + ".example.invalid.", HostName="sample")


class Setup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.path = self.home / "private" / "config.json"
        self.state = dict(Self=device("laptop-a", "fixture-a"),
                          Peer=dict(one=device("node-a", "fixture-b"), two=device("node-b", "fixture-c")))
        self.options = dict(peer=["laptop-a"], worker=["node-a"])
        mock = patch.object(mesh, "tailscale", return_value=self.state)
        self.daemon = mock.start()
        self.addCleanup(mock.stop)

    def init(self, **kwargs):
        return onboarding.initialize(self.path, **self.options, **kwargs)

    def test_explicit_peers_write_once(self):
        preview = self.init(dry_run=True)
        self.assertFalse(self.path.parent.exists())
        self.assertEqual(preview["role"], "initiator-only")
        self.assertNotIn("fixture-a", json.dumps(preview))
        self.init()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        original = self.path.read_bytes()
        self.assertIn(b'\n  "members"', original)
        self.assertEqual(mesh.registry(self.path), dict(
            members={"laptop-a": "fixture-a", "node-a": "fixture-b"}, workers=["node-a"]))
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.init()
        self.assertEqual(self.path.read_bytes(), original)

    def test_enrollment_validation(self):
        for peers, workers in (([], ["node-a"]), (["laptop-a"], []), (["laptop-a"], ["node-c"]),
                               (["laptop-a"], ["laptop-a"]), (["laptop-a"], ["node-a", "node-a"])):
            with self.subTest(peers=peers, workers=workers), self.assertRaises(ValueError):
                onboarding.initialize(self.path, peer=peers, worker=workers)
        with self.assertRaisesRegex(ValueError, "initiator"):
            self.init(slots=1)
        for field, value in (("Expired", True), ("MachineAuthorized", False), ("ID", "fixture-a")):
            with patch.dict(self.state["Peer"]["one"], {field: value}), self.assertRaises(ValueError):
                self.init()
        self.state["Peer"]["three"] = device("node-a", "fixture-d")
        with self.assertRaisesRegex(ValueError, "one device"):
            self.init()
        self.assertFalse(self.path.exists())

    def test_shared_or_redirected_directory_refused(self):
        self.path.parent.mkdir()
        self.path.parent.chmod(0o755)
        for dry in (True, False):
            with self.assertRaisesRegex(ValueError, "private.*chmod 700"):
                self.init(dry_run=dry)
        alias = self.home / "alias"
        alias.symlink_to(self.path.parent)
        with self.assertRaisesRegex(ValueError, "redirected"):
            onboarding.initialize(alias / "config.json", dry_run=True, **self.options)
        self.assertFalse(self.path.exists())

    def test_missing_command_differs_from_a_daemon_failure(self):
        self.init()
        self.daemon.side_effect = FileNotFoundError()
        self.assertIn("missing from PATH", json.dumps(doctor.inspect(self.path)))
        with self.assertRaisesRegex(ValueError, "missing from PATH"):
            onboarding.initialize(self.home / "other", **self.options)

    def test_linux_checks_delegation_to_the_user_manager(self):
        from tools import rally_sandbox
        user = self.home / "user-group"
        user.mkdir()
        (self.home / "cgroup.controllers").write_text("cpu memory pids")
        with (patch.object(doctor.scope, "CGROUPS", self.home),
              patch.object(doctor.subprocess, "check_output", return_value="/user-group\n"),
              patch.object(doctor, "command", return_value=True),
              patch.object(rally_sandbox, "landlock_abi", return_value=rally_sandbox.MIN_ABI)):
            for available, ok in (("cpu pids", False), ("memory pids cpu", True)):
                (user / "cgroup.controllers").write_text(available)
                report = doctor.Report()
                doctor.linux(report)
                self.assertEqual(report.data["ok"], ok)

    def test_live_distinguishes_machine_limits_and_version_skew_from_pool_capacity(self):
        self.init()
        ready = dict(machine="node-a", state="busy", slots=2, occupied=1, spare_mib=4096,
                     default_mib=2048, pools=[dict(free=2)])
        with patch.object(mesh.Mesh, "name", "laptop-a"), patch.object(mesh.Mesh, "gather") as gather:
            for changes, detail in (({}, "available provider"), (dict(state="full"), "slot"),
                                    (dict(occupied=2), "slot"), (dict(spare_mib=512), "memory"),
                                    (dict(launcher_revision="a"*40, receiver_revision="b"*40), "revisions differ")):
                gather.return_value = {"node-a": ready | changes}
                last = doctor.inspect(self.path, live=True)["checks"][-1]
                self.assertEqual(last["status"], "warning" if changes else "ok")
                self.assertIn(detail, last["detail"])

    def test_generated_budgets_fit_and_doctor_catches_impossible_or_busy_workers(self):
        config, samples = deployment(self.home)
        job = config["jobs"]["sample"]
        revision = "a" * 40
        release = self.home / ".local/share/rally-tools/releases" / revision
        (release / "tools").mkdir(parents=True)
        (release / "tools/rally_run.py").touch(mode=0o700)
        (release / "rally-run").symlink_to("tools/rally_run.py")
        for total in (2048, 4096, 8192, 9216, 16384, 32768):
            available = total - min(total // 4, 1024)
            with (self.subTest(total=total), patch.object(Path, "home", return_value=self.home),
                  patch.object(onboarding, "version", return_value=revision), patch("platform.system", return_value="Linux"),
                  patch.object(onboarding.os, "sysconf", side_effect=lambda k: 4096 if k == "SC_PAGE_SIZE" else total * 256),
                  patch.object(doctor.observations, "memory_mib", return_value=available) as memory):
                worker = onboarding.linux_worker(job["harness"], "pool-a", self.home / "meter", None, None)
                node = worker["node"]
                budget = orders.memory_mib(worker, {}, None)
                sample = dict(samples["node-a"], available_mib=available)
                ranked, reasons = placement.rank(dict(job, mib=budget), {"node-a": node},
                                                  {"node-a": sample}, [], [], time.time())
                self.assertEqual(ranked, ["node-a"], reasons)
                report = doctor.Report()
                doctor.resources(report, worker, node)
                memory.return_value = budget
                doctor.resources(report, worker, node)
                ceiling = total - node["reserve_mib"]
                doctor.resources(report, dict(worker, default_mib=ceiling), dict(node, max_mib=ceiling))
                self.assertEqual([item["status"] for item in report.data["checks"]], ["ok", "warning", "error"])

    def test_doctor_initiator_no_writes_or_remote_calls_by_default(self):
        self.init()
        before = self.path.read_bytes()
        with patch.object(mesh.Mesh, "name", "laptop-a"), patch.object(mesh.Mesh, "gather") as gather:
            report = doctor.inspect(self.path)
            self.assertTrue(report["ok"])
            gather.assert_not_called()
            gather.return_value = {"node-a": dict(unreachable=True, reason="private")}
            report = doctor.inspect(self.path, live=True)
            self.assertFalse(report["ok"])
            self.assertNotIn("private", json.dumps(report))
            self.assertEqual(gather.call_args.args[0]["body"], dict(action="load"))
            gather.return_value = {"node-a": dict(machine="node-a", state="full", pools=[])}
            report = doctor.inspect(self.path, live=True)
            self.assertTrue(report["ok"])
            self.assertEqual(report["checks"][-1]["status"], "warning")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_live_checkout_probe_does_not_publish_paths_or_create_work(self):
        from tools.dispatcher import peer
        self.init()
        before = self.path.read_bytes()
        project = self.home / "projects" / "sample"
        config, samples = deployment(self.home)
        roster = dict(mesh.registry(self.path), node=config["nodes"]["node-a"])
        destination = peer.Destination(roster, "node-a", self.home, routes=object())
        samples["node-a"]["pools"] = {"pool-a": samples["node-a"]["pool"]}
        destination.report = dict(samples=samples)

        def load(message):
            self.assertEqual(message["project"], "")
            body = message["body"]
            self.assertEqual(body["action"], "load")
            self.assertEqual(body["project"], "sample")
            self.assertFalse(body.keys() - {"action", "project", "repo"})
            with patch.object(Path, "home", return_value=self.home):
                row = destination.accept("laptop-a", dict(message, target="node-a"))
            self.assertEqual((row["queued"], row["active"]), (0, 0))
            return {"node-a": row}

        with patch.object(mesh.Mesh, "name", "laptop-a"), patch.object(mesh.Mesh, "gather", side_effect=load) as gather:
            for options in (dict(project="sample"), dict(live=True, repo="sample"),
                            dict(live=True, project="../private"), dict(live=True, project="sample", repo="..")):
                self.assertFalse(doctor.inspect(self.path, **options)["ok"])
            gather.assert_not_called()
            args = dict(live=True, project="sample")
            missing = doctor.inspect(self.path, **args)
            self.assertFalse(missing["ok"])
            self.assertIn("Canonical checkout missing", str(missing))
            self.assertFalse(project.exists())
            for clone in ("sample-a", "sample-b"):
                (project / clone / ".git").mkdir(parents=True)
            ambiguous = doctor.inspect(self.path, **args)
            self.assertIn("--repo NAME", str(ambiguous))
            found = doctor.inspect(self.path, repo="sample-a", **args)
            self.assertTrue(found["ok"], found)
            self.assertIn("Canonical checkout found", str(found))
            self.assertEqual(gather.call_args.args[0]["body"]["repo"], "sample-a")
            self.assertNotIn(str(project), str(missing) + str(ambiguous))
            self.assertNotIn("sample-b", str(ambiguous))
            self.assertFalse((project / "worktrees").exists())
        self.assertEqual(self.path.read_bytes(), before)

    def test_live_recovery_guidance_is_redacted_and_includes_unreachable_workers(self):
        self.options["worker"].append("node-b")
        self.init()
        now = time.time()
        row = dict(machine="node-a", state="idle", slots=2, spare_mib=3000, pools=[
            dict(free=1, quota_at=now, quota_until=now+30, quota_pct=6, quota_resets_at=now+60,
                 weekly_pct=54, weekly_resets_at=now+3600, registration_warning="registration conflict /private"),
            dict(free=0, capability_blocker="missing 1 declared registration")],
            provider_blockers=dict(a="active login changed during collection, private",
                                   b="active login observation stale or in the future", c="private"),
            project_blocker="private", project_available=False)
        with (patch.object(mesh.Mesh, "name", "laptop-a"),
              patch.object(mesh.Mesh, "gather", return_value={"node-a": row})):
            report = doctor.inspect(self.path, live=True, project="sample")
        self.assertFalse(report["ok"])
        for expected in ("Login changed", "rally collect", "Optional registration drift", "Required registration",
                         "Weekly remaining 54%", "Lowest remaining 6%", "Checkout unconfirmed",
                         "node-b", "No confirmed worker response"):
            self.assertIn(expected, str(report))
        self.assertNotIn("private", str(report))


    def test_malformed_roster_and_daemon_faults_are_actionable(self):
        self.daemon.side_effect = OSError("private")
        with self.assertRaisesRegex(ValueError, "Tailscale"):
            self.init()
        self.path.parent.mkdir(mode=0o700)
        for text in ('{"private": ', "null", "[]", '{"members": {"sample": "private"}}'):
            self.path.write_text(text)
            self.path.chmod(0o600)
            report = doctor.inspect(self.path)
            self.assertFalse(report["ok"])
            self.assertNotIn("private", json.dumps(report))

    def test_doctor_checks_rules_even_for_unused_workloads(self):
        for key in ("memory_mib", "memory_floor_mib"):
            for invalid in ({"projects": {"sample": 0}}, {"kinds": {"": 8192}}, {"capabilities": {"broken name": 1024}},
                            {"heavy": False}, {"unknown": 2048}):
                report = doctor.Report()
                doctor.memory_rules(report, {key: invalid})
                self.assertFalse(report.data["ok"], invalid)
                self.assertEqual(report.data["checks"][0]["check"], key)
        report = doctor.Report()
        doctor.memory_rules(report, dict(memory_floor_mib={"kinds": {"compile": 8192}}))
        self.assertTrue(report.data["ok"])

    def test_worker_pin_capacity_and_meter(self):
        self.state["Self"], self.state["Peer"]["one"] = self.state["Peer"]["one"], self.state["Self"]
        revision = "a" * 40
        release = self.home / ".local/share/rally-tools/releases" / revision
        launcher = release / "rally-run"
        binary = release / "tools/rally_run.py"
        binary.parent.mkdir(parents=True)
        binary.touch(mode=0o700)
        (release / "tools/dispatcher").mkdir()
        (release / "tools/dispatcher/worker.py").touch()
        launcher.symlink_to("tools/rally_run.py")
        cache = self.home / "meter.json"
        options = dict(harness="pi", pool="pool-a", meter=cache, slots=2, max_mib=16384)
        with (patch.object(Path, "home", return_value=self.home), patch.object(onboarding, "version", return_value=revision),
              patch("platform.system", return_value="Linux"),
              patch.object(onboarding.os, "sysconf", side_effect=lambda k: 4096 if k == "SC_PAGE_SIZE" else 2**23)):
            with self.assertRaisesRegex(ValueError, "harness"):
                self.init()
            with self.assertRaisesRegex(ValueError, "exceeds"):
                self.init(**dict(options, max_mib=32768))
            self.assertEqual(self.init(**options)["role"], "worker")
        config = mesh.registry(self.path)
        self.assertEqual(config["node"]["launcher"], str(launcher))
        self.assertEqual(config["node"]["max_mib"], 16384)
        self.assertEqual(config["default_mib"], 8192)
        pool = dict(harness="pi", model="example", provider="fixture", slots=2, status="ok", windows=[],
                    auth_verified=True, model_verified=True, account="private")
        with (patch("platform.system", return_value="Linux"), patch.object(mesh.Mesh, "name", "node-a"),
              patch.object(doctor.observations, "physical_mib", return_value=32768),
              patch.object(doctor, "linux"), patch.object(doctor.shutil, "which", return_value=str(binary))):
            self.assertIn("Meter file missing", json.dumps(doctor.inspect(self.path)))
            for offset in (0, -1000):
                cache.write_text(json.dumps(dict(observed_at=time.time()+offset, pools={"pool-a": pool})))
                report = doctor.inspect(self.path)
                self.assertNotIn("private", json.dumps(report))
                self.assertEqual(report["ok"], offset == 0, report)
            config["node"]["sync"] = {"example": {}}
            self.path.write_text(json.dumps(config))
            self.assertIn("pi registration missing", json.dumps(doctor.inspect(self.path)))

    def test_native_doctor_inspects_enrollment_without_running_work(self):
        from tools.dispatcher import darwin
        node = dict(role="worker", os="Darwin", slots=1, native=dict(mode="existing-user", worker_uid=501),
                    light_only=False, launcher=str(self.home / ".local/share/rally-tools/releases" / ("a"*40) / "rally-run"),
                    capabilities={}, reserve_mib=100, max_mib=8192, max_load=1, ttl=90)
        with (patch("platform.system", return_value="Darwin"), patch.object(darwin, "authorize") as auth,
              patch.object(darwin, "executable") as tool, patch.object(darwin, "verify") as verify,
              patch.object(doctor.observations, "memory_mib", return_value=8192)):
            for issue in (None, ValueError("private")):
                auth.side_effect = issue
                report = doctor.Report()
                report.data["local"] = "node-a"
                doctor.worker(report, {"node": node}, node)
                check = next(item for item in report.data["checks"] if item["check"] == "native")
                self.assertEqual(check["status"], "error" if issue else "ok")
                self.assertNotIn("private", check["detail"])
            tool.assert_any_call("tmux")
            verify.assert_not_called()
