"""Native dispatch, private supervisor and refusal paths. No real sessions or agents."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tests.conformance_fixture import deployment, write_meter
from tools.dispatcher import conformance, darwin, darwin_process, desktop, observations, permit, placement
from tools.dispatcher import client, intake, meter, peer, record, rollout, routes, scope, seatbelt, worker
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store


IDS = dict(worker_uid=502, desktop_uid=501)
REVISION = "b" * 40
PIN = "/home/operator/.local/share/rally-tools/releases/" + REVISION + "/rally-run"
NATIVE = dict(backend=desktop.BACKEND, accounts=IDS, launcher=PIN)
LOGIN = dict(mode="existing-user", worker_uid=501)
PERSONAL = dict(backend=desktop.USER_BACKEND, accounts=LOGIN, launcher=PIN)
SHARED_LIMITS = dict(desktop.LIMITS, uid_processes=300, processes=428)


class NativeDispatch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config, self.samples = deployment(self.root)
        self.node = self.config["nodes"]["node-b"] = dict(self.config["nodes"]["node-a"],
            os="Darwin", native=IDS, launcher=PIN, slots=1, light_only=True, requests=True,
            worker="/home/operator/projects/rally/Rally/tools/dispatcher/worker.py",
            request_route=dict(helper=["mail"], worker="/example/worker.py"))
        self.config["nodes"]["node-a"]["requests"] = True
        self.sample = self.samples["node-b"] = dict(self.samples["node-a"],
            os="Darwin", worker="node-b", native=NATIVE, verified_limits=desktop.LIMITS,
            session_policy="protect-all", registration_policy="add-missing")
        self.job = self.config["jobs"]["sample"]
        self.job["targets"]["node-b"] = "/home/operator/projects/sample/worktrees/fresh"
        self.job["request_from"] = ["node-a", "node-b"]
        self.adapter = routes.Routes(self.config)
        self.store = Store(self.root / "test.db")
        self.addCleanup(self.store.db.close)
        self.engine = Engine(self.store, self.adapter, self.root)
        write_meter(self.config)

    def reserve(self):
        job = dict(self.job, targets={"node-b": self.job["targets"]["node-b"]})
        task = self.store.submit(job)
        attempt = self.store.reserve(task, self.config["nodes"], self.samples)
        self.assertEqual(attempt["machine"], "node-b")
        return attempt

    def test_cross_machine_admission_and_completion_are_bound_to_native_reservation(self):
        attempt = self.reserve()
        run = attempt["run"]
        def reply(node, op, args=None, **kwargs):
            self.assertIs(node, self.node)
            self.assertEqual(args["native"], NATIVE)
            if op == "probe":
                return dict(self.sample)
            if op == "verify-workspace":
                return dict(args, verified=True)
            self.assertEqual(op, "prepare")
            self.assertEqual(args["run"], run)
            self.assertEqual(args["session"], attempt["session"])
            return dict(prepared=run)

        def forward(argv, **kwargs):
            self.assertEqual(record.guard(self.config, self.store, argv[1:], self.adapter), run)
            with self.assertRaises(ValueError):
                record.guard(self.config, self.store, argv[1:], self.adapter)

        with patch.object(routes, "remote", side_effect=reply), patch.object(routes, "invoke", side_effect=forward):
            self.engine.start(attempt)
        success = dict(native=NATIVE, admitted=True, entered=True, run=run, code=0, ended=time.time(),
                       budget_mib=attempt["mib"], limits=desktop.LIMITS, peak_bytes=123, empty=True)
        self.assertFalse(scope.matches(success, run, attempt["mib"]))
        for change in (dict(entered=False), dict(empty=False), dict(native={}), dict(limits={}),
                       dict(budget_mib=1), dict(peak_bytes=None), dict(peak_bytes=999 * scope.MIB)):
            with patch.object(self.adapter, "request", return_value=dict(success, **change)), self.assertRaises(ValueError):
                self.engine.observe(attempt)
            self.assertTrue(self.store.active())
        with patch.object(self.adapter, "request", return_value=success):
            self.engine.observe(attempt)
        self.assertEqual(self.store.get(attempt["task"])["state"], "succeeded")
        self.assertTrue(conformance._history(self.store))
        self.store.db.execute("UPDATE attempt SET sample='{}'")
        self.assertFalse(conformance._history(self.store))

    def test_cancel_or_disconnect_cannot_release_a_private_session(self):
        attempt = self.reserve()
        self.store.claim(attempt, "launch/1")
        self.store.cancel(attempt["task"])
        for status in (dict(unknown=True), dict(native=NATIVE, session_present=False),
                       dict(native=NATIVE, ended=True, empty=False, failure="failed")):
            with patch.object(self.adapter, "request", return_value=dict(status, run=attempt["run"])):
                if status.get("unknown") or status.get("ended"):
                    with self.assertRaises(ValueError):
                        self.engine.observe(attempt)
                else:
                    self.engine.observe(attempt)
            self.assertEqual(len(self.store.active()), 1)

    def test_refuse_changed_account_before_handoff(self):
        attempt = self.reserve()
        self.node["native"] = dict(IDS, worker_uid=504)
        new = dict(self.sample, native=desktop.policy(self.node))
        with patch.object(self.adapter, "sample", return_value=new), self.assertRaisesRegex(ValueError, "changed"):
            self.engine.start(attempt)
        self.assertEqual(self.store.rows("SELECT * FROM effect"), [])

    def test_route_exceptions_are_narrow(self):
        with patch.object(routes, "remote", return_value={"mailbox_uid": 501}) as remote:
            self.adapter.request("node-b", "exchange", {})
            self.assertEqual(remote.call_args.args, (self.node["request_route"], "exchange", dict(mailbox_uid=501)))
            self.adapter.request("node-b", "verify")
            self.assertEqual(remote.call_args.args, (self.node, "verify", dict(native=NATIVE)))
            for op in ("snapshot", "restore", "proof-kill", "proof-restore", "export"):
                with self.assertRaises(ValueError):
                    self.adapter.request("node-b", op, {})
            self.assertEqual(remote.call_count, 2)
        with self.assertRaises(ValueError):
            worker.execute("exchange", {"mailbox_uid": os.geteuid() + 1})

    def test_configured_single_light_slot_still_requires_fresh_work(self):
        def eligible(job, sample):
            return placement.rank(job, {"node-b": self.node}, {"node-b": sample}, [], [], time.time())[0]
        self.assertTrue(conformance._policy(self.node))
        self.assertTrue(conformance._live(self.node, self.sample, time.time()))
        self.assertEqual(eligible(self.job, self.sample), ["node-b"])
        for change in (dict(native=None), dict(verified_limits={}), dict(session_policy="none"),
                       dict(advisory=True), dict(sessions=["reserved"])):
            self.assertFalse(eligible(self.job, dict(self.sample, **change)))
        for field in ("heavy", "proof", "replayable", "resume_id"):
            self.assertFalse(eligible(dict(self.job, **{field: True}), self.sample))
        for change in (dict(slots=True), dict(slots=0), dict(slots=-1), dict(slots=1.5),
                       dict(light_only=1), dict(os="Linux"),
                       dict(native=dict(IDS, worker_uid=501)), dict(native=dict(IDS, worker_uid=0))):
            self.assertFalse(desktop.enabled(dict(self.node, **change)))

    def test_native_worktree_is_automatically_placeable_without_a_reservation(self):
        harness = self.job["harness"]
        order = dict(harness=harness, model=self.job["model"], scope="worktree", agents=2)
        self.sample["pools"] = {"pool-a": self.sample["pool"]}
        row = peer.snapshot(self.store, "node-b", dict(samples=self.samples), self.node)
        self.assertEqual(client.placement({"node-b": row}, order)["target"], "node-b")
        job = dict(self.job, **order, order_id="a" * 32)
        self.assertFalse(placement.policy_rejections(job, "node-b", self.node, self.sample, time.time()))
        for change in (dict(persistent=True), dict(scope="read-only"), dict(input_digest="1" * 64)):
            with self.assertRaises(ValueError):
                client.placement({"node-b": row}, dict(order, **change))
            self.assertTrue(placement.policy_rejections(dict(job, **change), "node-b", self.node, self.sample, time.time()))

    def test_native_slots_count_each_run_once_and_still_require_distinct_workspaces(self):
        self.node.update(slots=2, light_only=False)
        self.job["heavy"] = True
        self.sample["pool"]["free"] = 4
        self.assertTrue(conformance._policy(self.node))
        self.assertFalse(desktop.ready(self.node, self.sample))
        self.sample["native_slots"] = 2
        self.assertTrue(desktop.ready(self.node, self.sample))
        first = self.reserve()
        self.sample["sessions"] = [first["run"]]
        def load():
            row = peer.snapshot(self.store, "node-b", dict(samples=self.samples), self.node)
            return row["occupied"], row["slots"], row["state"]
        self.assertEqual(load(), (1, 2, "busy"))
        def reserve(leaf):
            job = dict(self.job, targets={"node-b": "/home/operator/projects/sample/worktrees/" + leaf})
            return self.store.reserve(self.store.submit(job), self.config["nodes"], self.samples)
        self.assertIsNone(reserve("fresh"))
        second = reserve("second")
        self.assertIsNotNone(second)
        self.assertEqual(load(), (2, 2, "full"))
        self.sample["sessions"].append(second["run"])
        self.assertEqual(load(), (2, 2, "full"))
        self.assertIsNone(reserve("third"))

    def test_native_admission_preserves_generated_workspace_identity(self):
        order = "a" * 32
        self.job.update(order_id=order, branch="lane/" + order, repo="repo", scope="worktree")
        self.job["targets"]["node-b"] = "/home/operator/projects/sample/worktrees/order-" + order
        attempt = self.reserve()
        job = self.store.get(attempt["task"])["job"]
        with patch.object(self.adapter, "sample", return_value=self.sample), \
                patch.object(self.adapter, "request", side_effect=lambda name, op, args: dict(args, verified=True)) as remote:
            admission = self.adapter.prepare(job, attempt, False, self.store)
        checked = remote.call_args.args[2]
        for field in ("order_id", "branch", "scope", "repo"):
            self.assertEqual(checked[field], job[field])
            self.assertEqual(admission[field], job[field])

    def test_slot_limit_reaches_native_admission_without_changing_enrollment(self):
        self.node.update(slots=3, light_only=False)
        self.node.pop("request_route")
        self.node["native"] = LOGIN
        self.sample.update(native=PERSONAL, native_slots=3, verified_limits=SHARED_LIMITS, compiler_verified=True)
        attempt = self.reserve()
        def reply(node, op, args, **kwargs):
            self.assertEqual(args["native"], PERSONAL)
            self.assertEqual(args["native_slots"], 3)
            if op == "probe":
                return dict(self.sample)
            self.assertEqual(op, "verify-workspace")
            return dict(args, verified=True)
        job = self.store.get(attempt["task"])["job"]
        with patch.object(routes, "remote", side_effect=reply):
            admission = self.adapter.prepare(job, attempt, False, self.store)
        self.assertEqual(desktop.native_slots(admission), 3)
        self.node["slots"] = 2
        with self.assertRaisesRegex(ValueError, "supervised route"):
            self.adapter.launch(job, attempt, False, admission, self.store)

    def test_release_only_selects_a_pinned_launcher_for_an_enrolled_worker(self):
        checkout, launcher = rollout.targets(self.node, REVISION)
        self.assertEqual(launcher, PIN)
        line = rollout.command(self.node, "node-b", REVISION, checkout, True, None)
        self.assertLess(line.index("id -u"), line.index("git fetch"))
        self.assertIn("--diff-filter=DT", line)
        self.assertIn("--native", line)
        self.assertIsNone(rollout.targets(dict(self.node, role="probe"), REVISION)[1])

    def test_signed_out_runtime_surfaces_with_stale_harness_without_inventing_capacity(self):
        harness = self.job["harness"]
        negative = dict(status="unavailable", auth_state="signed_out", auth_verified=False,
                        harness=harness, model_verified=False, model="unattested", detail="private")
        path = Path(self.config["pool_cache"])
        path.write_text(json.dumps(dict(observed_at=time.time(), pools={"pool-a": negative})))
        self.sample["harness_versions"] = {harness: "1.0.0"}
        with patch.object(routes, "remote", return_value=dict(self.sample)):
            sample = self.adapter.sample("node-b")
        public = peer.snapshot(self.store, "node-b", dict(samples={"node-b": sample}), self.node)
        self.assertEqual(public["pools"], [])
        self.assertIn(meter.SIGNED_OUT, public["blocker"])
        self.assertIn("harness stale", public["blocker"])
        self.assertNotIn("unattested", json.dumps(public))
        self.assertNotIn("private", json.dumps(public))
        with self.assertRaisesRegex(ValueError, meter.SIGNED_OUT):
            client.placement({"node-b": public}, dict(harness=harness))
        reasons = placement.policy_rejections(self.job, "node-b", self.node, sample, time.time())
        self.assertIn(meter.SIGNED_OUT, str(reasons))
        self.assertIn("harness stale", str(reasons))
        expired = dict(sample, unavailable_pools=[dict(sample["unavailable_pools"][0], until=time.time() - 1)])
        stale = peer.snapshot(self.store, "node-b", dict(samples={"node-b": expired}), self.node)
        self.assertNotIn(meter.SIGNED_OUT, stale["blocker"])
        self.assertIn("provider observation stale", stale["blocker"])
        self.assertNotIn(meter.SIGNED_OUT, str(placement.policy_rejections(
            self.job, "node-b", self.node, expired, time.time())))
        for explicit in ({}, dict(harness=harness)):
            order = dict(project="sample", target="node-b", task="sample", **explicit)
            task = intake.enqueue(self.store, self.config, order)
            receipt = intake.receipt(self.store, task)
            self.assertEqual(receipt["state"], "queued")
            self.assertIn(meter.SIGNED_OUT, receipt["blocker"])
            self.assertIsNone(receipt["model"])

    def test_existing_login_uses_one_route_and_checks_mailbox_without_native_enrollment(self):
        self.node["native"] = LOGIN
        with self.assertRaises(ValueError):
            routes.Routes(self.config)
        self.node.pop("request_route")
        adapter = routes.Routes(self.config)
        with patch.object(routes, "remote", return_value={"mailbox_uid": 501}) as remote:
            adapter.request("node-b", "exchange", {})
            self.assertEqual(remote.call_args.args, (self.node, "exchange", dict(mailbox_uid=501)))
            remote.return_value = {"mailbox_uid": 502}
            with self.assertRaises(ValueError):
                adapter.request("node-b", "exchange", {})
            adapter.request("node-b", "probe", {})
            self.assertEqual(remote.call_args.args, (self.node, "probe", dict(native=PERSONAL)))
        checkout, _ = rollout.targets(self.node, REVISION)
        line = rollout.command(self.node, "node-b", REVISION, checkout, True, None)
        self.assertLess(line.index("native.json"), line.index("git fetch"))
        self.assertNotIn("tools/rally_run.py", line)

    def test_existing_login_requires_matching_limits_and_sandboxed_compiler(self):
        self.node.pop("request_route")
        self.node["native"] = LOGIN
        self.sample.update(native=PERSONAL, verified_limits=SHARED_LIMITS, compiler_verified=True)
        self.assertTrue(desktop.ready(self.node, self.sample))
        for change in (dict(native=NATIVE), dict(compiler_verified=False),
                       dict(verified_limits=desktop.LIMITS), dict(verified_limits=dict(SHARED_LIMITS, processes=900))):
            self.assertFalse(desktop.ready(self.node, dict(self.sample, **change)))
        for invalid in (dict(LOGIN, worker_uid=True), dict(LOGIN, worker_uid=0), dict(LOGIN, mode="automatic"),
                        dict(LOGIN, desktop_uid=501), dict(worker_uid=501), dict(IDS, desktop_uid=502)):
            self.assertFalse(desktop.accounts(invalid))
        for invalid in (dict(PERSONAL, backend=desktop.BACKEND), dict(PERSONAL, accounts=IDS)):
            with self.assertRaises(ValueError):
                desktop.check_operation("Darwin", "prepare", invalid)
        attempt = self.reserve()
        status = dict(native=PERSONAL, admitted=True, entered=True, run=attempt["run"], code=0,
                      ended=time.time(), budget_mib=attempt["mib"], peak_bytes=123, empty=True,
                      limits=dict(SHARED_LIMITS, processes=431, uid_processes=303))
        self.assertTrue(desktop.completed(status, attempt["run"], attempt["mib"], self.sample))
        for limits in (desktop.LIMITS, dict(SHARED_LIMITS, processes=429), dict(SHARED_LIMITS, uid_processes=False)):
            self.assertFalse(desktop.completed(dict(status, limits=limits), attempt["run"], attempt["mib"], self.sample))


class NativeMemory(unittest.TestCase):
    REPORT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                 12800.
Pages active:              832000.
Pages inactive:            412000.
Pages speculative:          10240.
Pages purgeable:            62000.
File-backed pages:         288768.
Pages occupied by compressor: 102400.
"""

    def read(self, pressure, report=None):
        with patch.object(observations, "output", side_effect=[report or self.REPORT, pressure]) as run:
            result = observations.memory_mib("Darwin")
            self.assertEqual(run.call_args_list[0].args, ("vm_stat",))
            if run.call_count > 1:
                self.assertEqual(run.call_args.args, ("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"))
            return result

    def test_normal_pressure_discounts_only_file_cache_once(self):
        self.assertEqual(self.read("1\n"), 200 + 2176)
        self.assertEqual(self.read("1", self.REPORT.replace("412000", "6400")), 200 + 50)
        self.assertEqual(self.read("1", self.REPORT.replace("288768", "1000")), 200)
        self.assertEqual(self.read("1", self.REPORT.replace("16384", "4096")), (200 + 2176) // 4)

    def test_pressure_or_missing_evidence_uses_free_pages_only(self):
        for level in ("2", "4", "unknown", "0", OSError(), subprocess.TimeoutExpired("sysctl", 12)):
            self.assertEqual(self.read(level), 200)
        for field in ("Pages inactive", "Pages speculative", "File-backed pages"):
            self.assertEqual(self.read("1", self.REPORT.replace(field, "missing")), 200)
        with self.assertRaisesRegex(ValueError, "vm_stat"):
            self.read("1", self.REPORT.replace("Pages free", "missing"))


class ProcessSampling(unittest.TestCase):
    def test_only_the_private_session_counts_with_a_shared_uid(self):
        # A real foreground process and pipe. No terminal, agent or tmux server.
        program = """
import os, subprocess, sys
from tools.dispatcher.darwin_process import Monitor, snapshot
monitor = Monitor(True)
with subprocess.Popen([sys.executable, '-I', '-B', '-S', '-c', 'import sys; sys.stdin.read()'],
                      stdin=subprocess.PIPE) as child:
    try:
        pending = monitor.pending(snapshot())
    finally:
        child.communicate()
    if pending != {child.pid} or not monitor.drain(child)['empty']:
        raise SystemExit(1)
"""
        subprocess.run([sys.executable, "-B", "-S", "-c", program], cwd=Path(__file__).resolve().parents[1],
                       start_new_session=True, check=True)


class UserAccounting(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(os, "getpid", return_value=10))
        self.sid = self.enterContext(patch.object(os, "getsid", return_value=10))
        self.ceiling = self.enterContext(patch.object(darwin_process.resource, "getrlimit", return_value=(900, 900)))
        self.base = {10: (1, 42), 11: (1, 10)}

    def test_child_only_ceiling_preserves_space_for_desktop(self):
        rows = dict.fromkeys(range(300))
        self.assertEqual(darwin_process.limits(rows), SHARED_LIMITS)
        self.ceiling.return_value = (450, 900)
        with self.assertRaisesRegex(ValueError, "headroom"):
            darwin_process.limits(rows)

    def test_private_pane_only_counts_its_own_jobs(self):
        personal = {**self.base, 12: (1, 20000)}
        running = {**personal, 20: (10, 30), 21: (20, 50)}
        orphan = {**personal, 21: (1, 100)}
        self.sid.side_effect = lambda pid: 10 if pid in (0, 20, 21) else 1
        child = Mock()
        child.poll.side_effect = [None, 0, 0, 0]
        with patch.object(darwin_process, "snapshot", side_effect=[self.base, running, orphan, personal, personal]), \
                patch.object(time, "sleep") as pause:
            result = darwin_process.Monitor(True).drain(child)
        self.assertEqual(result["peak_bytes"], 100)
        self.assertEqual(pause.call_count, 3)
        child.wait.assert_not_called()

    def test_unknown_descendant_holds_capacity_without_terminating_work(self):
        self.sid.side_effect = lambda pid: 10 if pid == 0 else 1
        child = Mock()
        with patch.object(darwin_process, "snapshot", side_effect=[self.base, {**self.base, 20: (10, 5)}]), \
                self.assertRaisesRegex(ValueError, "descendant"):
            darwin_process.Monitor(True).drain(child)
        child.wait.assert_called_once()
        child.terminate.assert_not_called()
        child.kill.assert_not_called()
        self.sid.side_effect = None
        self.sid.return_value = 1
        with patch.object(darwin_process, "snapshot", return_value=self.base), self.assertRaisesRegex(ValueError, "pane"):
            darwin_process.Monitor(True)


@unittest.skipUnless(sys.platform == "darwin", "requires the macOS sandbox")
class NativeStartup(unittest.TestCase):
    def test_sandboxed_noop_with_resource_readback(self):
        # No home data, checkout grant, interactive terminal or cleanup.
        empty = Path("/private/var/empty")
        self.assertTrue(empty.is_dir() and not os.access(empty, os.W_OK))
        env = seatbelt.environment(empty, empty, empty, "inspection", "sample")
        child = seatbelt.start(["/usr/bin/true"], Path(__file__).resolve(), env, probe=True)
        child.communicate(b"")
        self.assertEqual(child.returncode, 0)


class NativeWorker(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.root)))
        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(patch.object(scope, "STATE", self.root / "state"))
        self.enterContext(patch.object(platform, "system", return_value="Darwin"))
        self.run_id = "1" * 32

    def test_protected_default_and_no_self_enrollment(self):
        for op in desktop.NATIVE_OPS:
            with self.assertRaises(ValueError):
                worker.execute(op, {})
        with patch.object(os, "geteuid", return_value=0), self.assertRaises(ValueError):
            worker.execute("verify", dict(native=NATIVE))
        with patch.object(os, "geteuid", return_value=501), patch.object(os, "getuid", return_value=501), \
                patch.object(Path, "stat", return_value=SimpleNamespace(st_uid=501)), self.assertRaises(ValueError):
            darwin.enrollment(IDS)

    def test_existing_user_requires_matching_local_opt_in_and_login(self):
        marker = self.root / ".local/share/rally-tools/native.json"
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps(LOGIN))
        marker.chmod(0o600)
        self.enterContext(patch.object(os, "geteuid", return_value=501))
        self.enterContext(patch.object(os, "getuid", return_value=501))
        self.enterContext(patch.object(os, "getgroups", return_value=[80]))
        self.enterContext(patch.dict(os.environ, TMUX="", SSH_AUTH_SOCK=""))
        self.enterContext(patch.object(darwin.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=str(self.root))))
        physical_stat = Path.stat
        def owned(path, **kwargs):
            info = physical_stat(path, **kwargs)
            return SimpleNamespace(st_mode=info.st_mode, st_uid=501, st_nlink=info.st_nlink)
        self.enterContext(patch.object(Path, "stat", owned))
        self.enterContext(patch.object(Path, "lstat", owned))
        self.assertEqual(darwin.enrollment(LOGIN), marker)
        for other in (dict(LOGIN, worker_uid=509), dict(LOGIN, desktop_uid=501)):
            with self.assertRaises(ValueError):
                darwin.enrollment(other)
        for field in ("TMUX", "SSH_AUTH_SOCK"):
            with patch.dict(os.environ, {field: "personal"}), self.assertRaises(ValueError):
                darwin.enrollment(LOGIN)
        marker.chmod(0o644)
        with self.assertRaises(ValueError):
            darwin.enrollment(LOGIN)

    def test_probe_compiles_with_the_installed_sdk_without_starting_discovery(self):
        dev = self.root / "Developer"
        self.enterContext(patch.object(seatbelt, "DEVELOPER_DIR", str(dev)))
        self.assertEqual(darwin._compiler(), ["/usr/bin/xcrun", "--no-cache", "--sdk", "macosx", "clang"])
        clang = dev / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang"
        sdk = dev / "Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk"
        header = sdk / "usr/include/sys/types.h"
        for path in (clang, header):
            path.parent.mkdir(parents=True)
            path.touch()
        child = Mock(returncode=0)
        with patch.object(darwin, "authorize", return_value=self.root / "policy"), \
                patch.object(darwin, "executable"), patch.object(seatbelt, "start", return_value=child) as start:
            self.assertTrue(darwin.verify(NATIVE, compile_check=True)["compiler_verified"])
            self.assertEqual(start.call_args.args[0], [str(clang), "-isysroot", str(sdk), "-fno-modules",
                                                       "-x", "c", "-fsyntax-only", "-"])
            self.assertTrue(start.call_args.kwargs["probe"])
            self.assertIn(b"<sys/types.h>", child.communicate.call_args.args[0])
            child.returncode = 1
            with self.assertRaisesRegex(ValueError, "SDK unavailable"):
                darwin.verify(NATIVE, compile_check=True)
            self.assertEqual(start.call_count, 2)  # Never bypass a failed check.
        outside = self.root / "other"
        clang.rename(outside)
        clang.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "developer tool"):
            darwin._compiler()

    def test_existing_user_probes_run_compiler_with_the_measured_limits(self):
        with patch.object(darwin, "authorize", return_value=self.root / "policy"), \
                patch.object(darwin, "executable"), patch.object(darwin_process, "snapshot", return_value=range(300)), \
                patch.object(darwin_process.resource, "getrlimit", return_value=(900, 900)), \
                patch.object(seatbelt, "start", return_value=Mock(returncode=0)) as start:
            result = darwin.verify(PERSONAL)
            self.assertTrue(result["compiler_verified"])
            self.assertEqual(start.call_args.kwargs["limits"], SHARED_LIMITS)
            self.assertEqual(result["verified_limits"], SHARED_LIMITS)
            self.assertIn("-fsyntax-only", start.call_args.args[0])

    def test_no_default_tmux_for_native_probe_or_status(self):
        with patch.object(darwin, "authorize"), patch.object(darwin, "verify", return_value=dict(native=NATIVE)), \
                patch.object(observations, "sessions", side_effect=AssertionError), \
                patch.object(worker, "session_present", side_effect=AssertionError), \
                patch.object(observations, "memory_mib", return_value=512):
            report = worker.execute("probe", dict(native=NATIVE))
            self.assertEqual(report["sessions"], [])
            result = worker.execute("status", dict(native=NATIVE, run=self.run_id))
            self.assertIn("unknown", result)

    def test_native_probe_counts_only_complete_matching_exits_as_free(self):
        folder = scope.STATE / self.run_id
        folder.mkdir(mode=0o700, parents=True)
        done = folder / "finished.json"
        with patch.object(darwin, "authorize"), patch.object(darwin, "verify", return_value=dict(native=NATIVE)), \
                patch.object(observations, "sessions", side_effect=AssertionError), \
                patch.object(observations, "memory_mib", return_value=512):
            args = dict(native=NATIVE, native_slots=3)
            for receipt in ("{", json.dumps(dict(run="2" * 32, empty=True)),
                            json.dumps(dict(run=self.run_id, empty=False))):
                done.write_text(receipt)
                self.assertEqual(worker.execute("probe", args)["local_free"], 2)
            done.write_text(json.dumps(dict(run=self.run_id, empty=True)))
            probe = worker.execute("probe", args)
            self.assertEqual((probe["native_slots"], probe["local_free"]), (3, 3))
            self.assertEqual(worker.execute("probe", dict(native=NATIVE))["local_free"], 1)
            for slots in (0, False, -1, "2"):
                with self.assertRaisesRegex(ValueError, "slot"):
                    worker.execute("probe", dict(args, native_slots=slots))

    def test_drain_waits_for_detached_work_and_two_quiet_samples(self):
        samples = [{1: 12, 2: 50}, {1: 11}, {1: 11, 3: 80}, {1: 11}, {1: 11}]
        snapshots = [{pid: (0, rss) for pid, rss in sample.items()} for sample in [{1: 11}, *samples]]
        # An unrelated sibling lane starts after this monitor and stays active.
        for sample in snapshots[1:]:
            sample[4] = (0, 500)
        with patch.object(darwin_process, "snapshot", side_effect=snapshots), patch.object(time, "sleep") as pause, \
                patch.object(os, "getpid", return_value=1), patch.object(os, "getsid", side_effect=lambda p: 4 if p == 4 else 1):
            result = darwin_process.Monitor(False).drain(Mock(**{"poll.return_value": 0}))
        self.assertEqual(pause.call_count, 4)
        self.assertEqual(result["peak_bytes"], 80)
        self.assertTrue(result["empty"])

    def test_inspection_requires_compiler_success_in_sandbox(self):
        child = Mock(returncode=0)
        with patch.object(darwin, "authorize", return_value=self.root / "policy"), \
                patch.object(darwin, "executable"), patch.object(seatbelt, "start", return_value=child) as start:
            result = worker.execute("verify", dict(native=NATIVE))
            self.assertTrue(result["compiler_verified"])
            self.assertIn("-fsyntax-only", start.call_args.args[0])
            self.assertTrue(start.call_args.kwargs["probe"])
            self.assertIn(b"#include", child.communicate.call_args.args[0])
            child.returncode = 1
            with self.assertRaisesRegex(ValueError, "SDK unavailable"):
                worker.execute("verify", dict(native=NATIVE))

    def test_no_receipt_if_sandbox_refused(self):
        env = seatbelt.environment(self.root, self.root, self.root, "test", "sample")
        def reject(argv, **kwargs):
            policy = argv[argv.index("-p") + 1]
            bootstrap = argv.index("-p") + 2
            self.assertEqual(argv[bootstrap:bootstrap + 6], [
                "/Applications/Xcode.app/Contents/Developer/usr/bin/python3",
                "-I", "-B", "-S", "-c", seatbelt.ENTRY])
            self.assertIn("(deny file-write-unlink)", policy)
            self.assertIn('(allow file-read-data (literal "/"))', policy)
            self.assertIn('(literal "/Library/Preferences/com.apple.dt.Xcode.plist")', policy)
            self.assertNotIn('(subpath "/")', policy)
            self.assertNotIn('(subpath "/Library/Preferences")', policy)
            self.assertNotIn("system-sched", policy)
            self.assertEqual(argv[:4], ["/usr/bin/nice", "-n", str(desktop.LIMITS["nice"]), seatbelt.EXEC])
            return Mock()
        with patch.object(subprocess, "Popen", side_effect=reject), self.assertRaisesRegex(ValueError, "sandbox"):
            seatbelt.start(["/usr/bin/true"], self.root / "marker", env, probe=True)

    def test_fresh_linked_checkout_one_use_launch_and_private_monitor(self):
        self.exercise_launch(NATIVE)

    def native_order(self):
        project = self.root / "projects/sample"
        repo = project / "repo"
        (repo / ".git").mkdir(parents=True)
        work = project / "worktrees" / ("order-" + self.run_id)
        home = scope.STATE / "homes/sample" / work.name
        grant = home.with_suffix(".workspace.json")
        marker = self.root / "marker"
        marker.write_text("private")
        self.enterContext(patch.object(darwin, "authorize", return_value=marker))
        request = dict(worker=platform.node(), native=PERSONAL, workspace=str(work), repo="repo",
                       order_id=self.run_id, scope="worktree", branch="lane/" + self.run_id, mounts={})
        def git(command, **options):
            if "rev-parse" in command:
                return SimpleNamespace(stdout=str(repo / ".git"))
            self.assertEqual(command[3:], ["worktree", "add", "-b", request["branch"], str(work), "HEAD"])
            self.assertEqual(list(work.iterdir()), [])
            admin = repo / ".git/worktrees" / work.name
            admin.mkdir(parents=True)
            (work / ".git").write_text("gitdir: " + str(admin))
            (admin / "gitdir").write_text(str(work / ".git"))
            (admin / "commondir").write_text("../..")
            return SimpleNamespace(stdout="")
        self.git = self.enterContext(patch.object(subprocess, "run", side_effect=git))
        self.enterContext(patch.object(subprocess, "check_output", return_value=request["branch"]))
        return request, work, home, grant

    def test_native_workspace_with_real_linked_git_metadata(self):
        repo = self.root / "projects/sample/repo"
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "-c", "user.name=sample", "-c", "user.email=sample@example.invalid",
                        "commit", "--allow-empty", "-qm", "fixture"], cwd=repo, check=True)
        work = repo.parent / "worktrees" / ("order-" + self.run_id)
        marker = self.root / "enrollment"
        marker.touch()
        request = dict(order_id=self.run_id, repo=repo.name, worker=platform.node(), native=PERSONAL,
                       scope="worktree", workspace=str(work), branch="lane/" + self.run_id, mounts={})
        for _ in range(2):
            self.assertTrue(darwin.verify_workspace(request, marker)["verified"])
        self.assertTrue((work / ".git").is_file())

    def test_generated_workspace_is_created_once_and_reserved_until_claimed(self):
        request, work, home, grant = self.native_order()
        request.update(harness="sample", view=dict(skills=dict(directory="sample/skills", entries={}),
                                                  mcp=dict(registry="sample/mcp.json", names=[], table="servers")))
        for _ in range(2):
            result = worker.execute("verify-workspace", request)
            self.assertTrue(result["verified"])
            self.assertEqual(result["scope"], "worktree")
            self.assertEqual(darwin.validate_workspace(request), (work, home))
        self.assertEqual(self.git.call_count, 2)  # One creation, one common-directory check.
        self.assertEqual(json.loads(grant.read_text())["order_id"], self.run_id)
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        self.assertEqual(grant.stat().st_mode & 0o777, 0o600)
        home.with_suffix(".used").write_text("{}")
        with self.assertRaisesRegex(ValueError, "already used"):
            worker.execute("verify-workspace", request)

    def test_existing_personal_checkout_never_acquires_a_generated_grant(self):
        request, work, home, grant = self.native_order()
        work.mkdir(parents=True)
        (work / "personal").write_text("preserve")
        with self.assertRaisesRegex(ValueError, "no matching"):
            worker.execute("verify-workspace", request)
        self.git.assert_not_called()
        self.assertFalse(home.exists())
        self.assertFalse(grant.exists())
        self.assertEqual((work / "personal").read_text(), "preserve")

    def test_generated_retry_refuses_replacement_at_the_same_path(self):
        request, work, home, grant = self.native_order()
        worker.execute("verify-workspace", request)
        work.rename(work.with_name("preserved"))
        work.mkdir()
        with self.assertRaisesRegex(ValueError, "no matching"):
            worker.execute("verify-workspace", request)
        self.assertEqual(self.git.call_count, 2)

    def test_explicit_reservation_retains_its_original_contract(self):
        request, work, home, grant = self.native_order()
        work.parent.mkdir()
        work.mkdir()
        self.git.side_effect(["git", "-c", "fixture", "worktree", "add", "-b", request["branch"], str(work), "HEAD"])
        home.mkdir(mode=0o700, parents=True)
        grant.write_text(json.dumps(dict(workspace=str(work), branch=request["branch"])))
        request.pop("order_id")
        self.assertTrue(worker.execute("verify-workspace", request)["verified"])
        self.git.assert_not_called()

    def test_generated_workspace_refuses_preexisting_home_or_invalid_scope(self):
        request, work, home, grant = self.native_order()
        home.mkdir(mode=0o700, parents=True)
        for changes in (dict(scope="read-only"), dict(branch="personal"), dict(mounts={"sample": "/tmp"}), {}):
            with self.assertRaises(ValueError):
                worker.execute("verify-workspace", dict(request, **changes))
        self.git.assert_not_called()
        self.assertFalse(grant.exists())
        self.assertFalse(work.exists())

    def test_failed_git_creation_leaves_no_native_home_or_grant(self):
        request, work, home, grant = self.native_order()
        self.git.side_effect = subprocess.CalledProcessError(1, ["git"])
        with self.assertRaises(subprocess.CalledProcessError):
            worker.execute("verify-workspace", request)
        self.assertFalse(grant.exists())
        self.assertFalse(home.exists())
        with self.assertRaisesRegex(ValueError, "no matching"):
            worker.execute("verify-workspace", request)

    def test_existing_user_private_checkout_one_use_launch_and_private_monitor(self):
        self.exercise_launch(PERSONAL)

    def test_existing_user_launch_with_another_private_lane_already_running(self):
        self.exercise_launch(PERSONAL, slots=2)

    def exercise_launch(self, native, *, slots=1):
        project = self.root / "projects/sample"
        repo = project / "repo"
        work = project / "worktrees/fresh"
        repo.mkdir(parents=True)
        def git(*args):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        git("init", "-q")
        git("-c", "user.name=sample", "-c", "user.email=sample@example.invalid",
            "commit", "--allow-empty", "-qm", "fixture")
        git("worktree", "add", "-qb", "fresh", str(work))
        home = scope.STATE / "homes/sample/fresh"
        home.mkdir(mode=0o700, parents=True)
        scope.STATE.chmod(0o700)
        marker = self.root / "policy"
        marker.write_text("preserve")
        run = self.run_id
        session = "sample-aaaaaaaaaaaa-g1"
        args = SimpleNamespace(project="sample", tmux=session, run_id=run, harness="sample",
                               restored=False, memory_mib=128)
        argv = ["--run-id", run, "--", "sample", "task"]
        request = dict(run=run, workspace=str(work), branch="fresh", harness="sample", session=session,
                       mib=128, native=native, expires=time.time()+60, digest=permit.digest(argv), worker=platform.node())
        siblings = []
        if slots > 1:
            request["native_slots"] = slots
            siblings = ["2" * 32]
            (scope.STATE / siblings[0]).mkdir(mode=0o700)
        self.enterContext(patch.object(os, "getsid", return_value=os.getpid()))
        if native == PERSONAL:
            with self.assertRaises(FileNotFoundError):
                darwin.validate_workspace(request)
            grant = home.parent / "fresh.workspace.json"
            grant.write_text(json.dumps(dict(workspace=str(work), branch="unrelated")))
            with self.assertRaisesRegex(ValueError, "reserved"):
                darwin.validate_workspace(request)
            grant.write_text(json.dumps(dict(workspace=str(work), branch="fresh")))
            self.enterContext(patch.object(darwin_process.resource, "getrlimit", return_value=(900, 900)))
        with patch.object(permit.trust, "seed", side_effect=AssertionError):
            permit.prepare(request)
        with patch.object(darwin, "authorize", return_value=marker), \
                patch.object(darwin, "executable", return_value="/usr/bin/true"), \
                patch.object(permit, "check_workspace", return_value=work), \
                patch.object(subprocess, "run") as execute, patch("builtins.print"):
            darwin.launch(args, argv, argv[3:], work, self.root)
            launch = execute.call_args
            socket = str(scope.STATE / run / "mux")
            self.assertEqual(launch.args[0][1:7], ["-f", "/dev/null", "-S", socket, "new-session", "-d"])
            self.assertNotIn("SSH_AUTH_SOCK", launch.kwargs["env"])
            self.assertCountEqual(darwin.occupied(), [*siblings, run])
            with self.assertRaisesRegex(ValueError, "slots occupied"):
                darwin.launch(args, argv, argv[3:], work, self.root)
            execute.assert_called_once()
        with self.assertRaisesRegex(ValueError, "unclaimed"):
            darwin.validate_workspace(request, claimed_by="2" * 32)
        if native == PERSONAL:
            grant.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "private"):
                darwin.validate_workspace(request, claimed_by=run)
            grant.chmod(0o600)
        with patch.dict(os.environ, TMUX=socket + ",123,0"), patch.object(darwin, "authorize", return_value=marker), \
                patch.object(permit, "check_workspace", return_value=work), \
                patch.object(darwin, "executable", return_value="/usr/bin/true"), \
                patch.object(darwin_process, "snapshot", return_value={os.getpid(): (1, 20)}), \
                patch.object(time, "sleep"), \
                patch.object(seatbelt, "start", return_value=Mock(**{"poll.return_value": 0})) as start:
            self.assertEqual(darwin.watch(run), 0)
            env = start.call_args.args[2]
            self.assertNotIn("TMUX", env)
            self.assertEqual(env["HOME"], str(home))
            self.assertEqual(env["PWD"], str(work))
            self.assertEqual(start.call_args.args[0], ["/usr/bin/true", "task"])
        self.assertEqual(darwin.occupied(), siblings)
        sample = dict(os="Darwin", native=native, compiler_verified=True,
                      verified_limits=desktop.LIMITS if native == NATIVE else SHARED_LIMITS,
                      session_policy="protect-all", registration_policy="add-missing")
        self.assertTrue(scope.matches(darwin.status(native, run), run, 128, sample))
        with self.assertRaisesRegex(ValueError, "already used"):
            darwin.validate_workspace(request)
        self.assertEqual(marker.read_text(), "preserve")
