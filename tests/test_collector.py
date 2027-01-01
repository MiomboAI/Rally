"""Exercise the reference collector against a private, inert stdio fixture."""
import contextlib
import fcntl
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tools.dispatcher import collector, doctor, meter, onboarding, orders
from tests.test_onboarding import device


class DedicatedCollector(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("platform.system", return_value="Linux"))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config_path = self.home / "roster.json"
        rev = "a" * 40
        release = self.home / ".local/share/rally-tools/releases" / rev
        (release / "tools").mkdir(parents=True)
        (release / "tools/rally_run.py").touch(mode=0o700)
        (release / "rally-run").symlink_to("tools/rally_run.py")
        with (patch.object(Path, "home", return_value=self.home),
              patch.object(onboarding, "version", return_value=rev),
              patch.object(onboarding.mesh, "tailscale", return_value=dict(Self=device("node-a", "fixture-a")))):
            opts = dict(peer=[], worker=["node-a"], dedicated=True, pool="pool-a")
            with self.assertRaisesRegex(ValueError, "dedicated"):
                onboarding.initialize(self.config_path, harness="pi", **opts)
            result = onboarding.initialize(self.config_path, harness="codex", **opts)
            self.assertEqual(result["next"], "rally collect --watch")
        self.config = json.loads(self.config_path.read_text())
        self.path = Path(self.config["pool_cache"])
        self.window = dict(usedPercent=10, resetsAt=time.time()+500)
        self.bucket = dict(primary=self.window, secondary=None)
        self.replies = {"initialize": {}, "account/read": {"account": dict(type="chatgpt", email="private")},
                        "account/rateLimits/read": dict(rateLimitsByLimitId=dict(codex=self.bucket)),
                        "model/list": dict(data=[dict(model="sample-1", isDefault=True),
                                                 dict(model="sample-2"), dict(model="sample-3", hidden=True)])}
        self.argv = []

    def invoke(self):
        script = """
import json,sys
replies = json.loads(sys.argv[1])
for line in sys.stdin:
    request = json.loads(line)
    method = request['method']
    if method == 'initialized':
        continue
    if method == 'account/read':
        assert request['params'] == {'refreshToken':False}
    print(json.dumps({'method':'notice'}), flush=True)
    print(json.dumps(dict(id=request['id'],result=replies[method])), flush=True)
"""
        original = subprocess.Popen

        def simulated(command, **kwargs):
            self.argv.append(command)
            return original([sys.executable, "-I", "-c", script, json.dumps(self.replies)], **kwargs)

        output = StringIO()
        with patch.object(subprocess, "Popen", simulated), contextlib.redirect_stdout(output):
            code = collector.run(self.config, self.config_path, watch=False)
        self.assertNotIn("private", output.getvalue())
        record = json.loads(output.getvalue())
        self.assertEqual(code, int(not record["ok"]))
        return record

    def test_collection_and_model_resolution(self):
        data = self.invoke()
        self.assertEqual(self.argv, [["codex", "app-server", "--listen", "stdio://"]])
        self.assertEqual(data["model"], "sample-2")
        self.assertEqual(data["local_limit"], 1)
        self.assertIsNone(data["provider_slots"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private", self.path.read_text())
        row = meter.configured(self.config, "pool-a", 90)
        self.assertIsNone(row["provider_slots"])
        self.assertEqual(row["free"], 1)
        job = orders.resolve(dict(authorization="fixture"), self.config, time.time())
        self.assertEqual((job["model"], job["effort"]), ("sample-2", orders.MAX_EFFORT["codex"]))
        report = doctor.Report()
        doctor.providers(report, self.config, self.config["node"], {"codex"})
        self.assertIn("provider slots unknown", str(report.data))
        self.assertTrue(report.data["ok"])
        with self.assertRaisesRegex(ValueError, "stale"):
            meter.configured(self.config, "pool-a", 90, time.time()+95)

    def test_sign_out_and_exhaustion_override_previous_capacity(self):
        self.assertTrue(self.invoke()["ok"])
        self.window.update(usedPercent=100)
        self.assertFalse(self.invoke()["ok"])
        with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted"):
            meter.configured(self.config, "pool-a", 90)
        self.replies["account/read"]["account"] = None
        self.assertFalse(self.invoke()["ok"])
        with self.assertRaisesRegex(meter.PoolUnavailable, "signed out"):
            meter.configured(self.config, "pool-a", 90)

    def test_secondary_limit_and_server_classification_also_block(self):
        for change in (dict(secondary=dict(usedPercent=100, resetsAt=time.time() + 120)),
                       dict(rateLimitReachedType="limit")):
            with self.subTest(change=change), patch.dict(self.bucket, change):
                self.assertFalse(self.invoke()["ok"])
                with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted"):
                    meter.configured(self.config, "pool-a", 90)

    def test_model_pages_do_not_assume_an_order_or_fallback(self):
        from unittest.mock import Mock
        reader = Mock()
        reader.call.side_effect = [dict(data=[dict(model="sample-3", isDefault=True)], nextCursor="next"),
                                   dict(data=[dict(model="sample-12"), dict(model="other-15")])]
        self.assertEqual(collector.selected_model(reader), "sample-12")
        self.assertEqual(reader.call.call_args.kwargs["cursor"], "next")
        reader.call.side_effect = [dict(data=[dict(model="example")])]
        with self.assertRaisesRegex(collector.ObservationError, "recommended"):
            collector.selected_model(reader)

    def test_malformed_or_unverified_observations_block_immediately(self):
        self.assertTrue(self.invoke()["ok"])
        for method, result in (("account/read", {"account": {"type": "apiKey"}}),
                               ("model/list", {"data": []}),
                               ("account/rateLimits/read", {"rateLimits": {}}),
                               ("account/rateLimits/read", {"rateLimits": {"primary": {"usedPercent": -1}}})):
            with self.subTest(method=method), patch.dict(self.replies, {method: result}):
                self.assertFalse(self.invoke()["ok"])
                with self.assertRaises(ValueError):
                    meter.configured(self.config, "pool-a", 90)
                self.assertNotIn("model", json.loads(self.path.read_text())["pools"]["pool-a"])

    def test_rejects_shared_accounts_and_unrelated_output_files(self):
        with patch.dict(self.config, shares={"pool-a": {"node-a": 1}}), self.assertRaisesRegex(ValueError, "Shared"):
            self.invoke()
        self.assertFalse(self.argv)
        self.path.write_text("{}\n")
        self.path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "occupied"):
            self.invoke()
        self.assertEqual(self.path.read_text(), "{}\n")

    def activate(self, *, recover_login=False):
        self.config_path = self.home / "parallel.json"
        with (patch.object(Path, "home", return_value=self.home),
              patch.object(onboarding, "version", return_value="a" * 40),
              patch.object(onboarding.mesh, "tailscale", return_value=dict(Self=device("node-a", "fixture-a")))):
            options = dict(peer=[], worker=["node-a"], active_login=True, harness="codex", pool="pool-a", slots=6,
                           recover_login=recover_login)
            for conflict in (dict(dedicated=True), dict(meter=self.path), dict(harness="pi")):
                with self.subTest(conflict=conflict), self.assertRaisesRegex(ValueError, "active-login"):
                    onboarding.initialize(self.config_path, **(options | conflict))
            result = onboarding.initialize(self.config_path, **options)
            self.assertEqual(result["next"], "rally collect" if recover_login else "rally collect --watch")
        self.config = json.loads(self.config_path.read_text())
        self.assertIs(self.config.get("recover_login", False), recover_login)
        self.path = self.home / "parallel.json.login"
        self.assertEqual(self.config["login_cache"], str(self.path))

    def test_mixed_account_observation_invalidates_previous_capacity_without_identity(self):
        self.activate()
        self.assertTrue(self.invoke()["ok"])
        reader = Mock()
        reader.call.side_effect = [{}, self.replies["account/read"], self.replies["account/rateLimits/read"],
                                   self.replies["model/list"], {"account": dict(type="chatgpt", email="private-new")}]
        with (patch.object(collector, "probe", side_effect=lambda _: collector.observe(reader)),
              contextlib.redirect_stdout(StringIO()) as output):
            self.assertEqual(collector.run(self.config, self.config_path, watch=False), 1)
        self.assertEqual(reader.call.call_args_list[-1].args, ("account/read",))
        self.assertEqual(reader.call.call_args_list[-1].kwargs, {"refreshToken": False})
        self.assertNotIn("private", output.getvalue() + self.path.read_text())
        row = json.loads(self.path.read_text())["pools"]["pool-a"]
        self.assertEqual(row["windows"], [])
        self.assertNotIn("model", row)
        with self.assertRaisesRegex(meter.PoolUnavailable, "login changed"):
            meter.configured(self.config, "pool-a", 90)
        self.assertTrue(self.invoke()["ok"])
        self.assertEqual(meter.configured(self.config, "pool-a", 90)["local_limit"], 6)

    def test_changed_login_recovers_after_short_cooldown_without_reusing_allowance(self):
        self.activate(recover_login=True)
        now = time.time()
        values = [collector.LoginChanged("changed"),
                  dict(harness=collector.HARNESS, auth_state="signed_in", auth_verified=True,
                       model_verified=True, model="sample", status="ok",
                       windows=[dict(status="ok", pct_remaining=34, resets_at=now + 900)])]
        refresh = collector.DemandRefresh(self.config, self.config_path, Mock())
        self.assertTrue(refresh.retryable(dict(reason="active login changed during collection")))
        with patch.object(collector, "probe", side_effect=values) as probe:
            for offset in (0, 4):
                with patch.object(collector.time, "time", return_value=now + offset):
                    refresh.collect()
                    with self.assertRaisesRegex(meter.PoolUnavailable, "login changed"):
                        meter.configured(self.config, "pool-a", 90)
            self.assertEqual(probe.call_count, 1)
            with patch.object(collector.time, "time", return_value=now + 5):
                self.assertTrue(refresh.collect())
                self.assertEqual(meter.configured(self.config, "pool-a", 90, include_quota=True)["quota_pct"], 34)
            self.assertEqual(probe.call_count, 2)

    def test_weekly_requires_one_definite_duration_independent_of_the_limiting_window(self):
        self.activate()
        self.window.update(windowDurationMins=300, usedPercent=82)
        secondary = dict(usedPercent=19, resetsAt=time.time()+900)
        self.bucket["secondary"] = secondary

        def read():
            self.assertTrue(self.invoke()["ok"])
            return meter.configured(self.config, "pool-a", 90, include_quota=True)

        for duration in (None, 300, "10080", True, 10079):
            secondary["windowDurationMins"] = duration
            self.assertNotIn("weekly_pct", read())
        secondary["windowDurationMins"] = 10080
        self.window.update(windowDurationMins=10080)
        self.assertNotIn("weekly_pct", read())
        self.window.update(windowDurationMins=300)
        row = read()
        self.assertEqual((row["quota_pct"], row["weekly_pct"]), (18, 81))
        self.assertEqual((row["quota_resets_at"], row["weekly_resets_at"]),
                         (self.window["resetsAt"], secondary["resetsAt"]))
        self.window.update(usedPercent=100)
        self.assertFalse(self.invoke()["ok"])
        with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted") as exc:
            meter.configured(self.config, "pool-a", 90, include_quota=True)
        self.assertEqual((exc.exception.quota["quota_pct"], exc.exception.quota["weekly_pct"]), (0, 81))
        report = doctor.Report()
        doctor.providers(report, self.config, self.config["node"], {"codex"})
        self.assertIn("Weekly remaining 81%", str(report.data))
        self.assertIn("Lowest remaining 0%", str(report.data))

    def test_recovery_renews_absent_stale_and_reset_windows_under_the_collector_lock(self):
        self.activate(recover_login=True)
        now = time.time()
        row = dict(harness=collector.HARNESS, auth_state="signed_in", auth_verified=True, model="sample",
                   model_verified=True, status="ok", windows=[dict(status="ok", pct_remaining=54, resets_at=now+500)])

        def recover(offset):
            with patch.object(collector.time, "time", return_value=now+offset):
                return collector.run(self.config, self.config_path, watch=False, recovery=True)

        with (patch.object(collector, "probe", return_value=row) as probe,
              contextlib.redirect_stdout(StringIO()) as output):
            self.assertEqual(recover(0), 0)
            probe.assert_called_once_with(self.home)
            self.assertEqual(recover(10), 0)
            self.assertEqual(probe.call_count, 1)
            with self.assertRaisesRegex(meter.PoolUnavailable, "stale"):
                meter.configured(self.config, "pool-a", 90, now=now+100)
            lock = os.open(self.home, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(ValueError, "Another collector"):
                    recover(100)
            finally:
                os.close(lock)
            self.assertEqual(probe.call_count, 1)
            row["windows"][0]["resets_at"] = now+105
            self.assertEqual(recover(100), 0)
            self.assertEqual(meter.configured(self.config, "pool-a", 90, now=now+101)["at"], now+100)
            row["windows"][0]["resets_at"] = now+300
            self.assertEqual(recover(105), 0)
            self.assertEqual(probe.call_count, 3)
            probe.side_effect = OSError("private")
            self.assertEqual(recover(140), 1)
            with self.assertRaisesRegex(meter.PoolUnavailable, "not verified"):
                meter.configured(self.config, "pool-a", 90, now=now+141)
            self.assertNotIn("private", self.path.read_text())
            self.assertEqual(output.getvalue(), "")

    def test_recovery_never_assumes_permission_or_takes_over_foreign_files(self):
        with self.assertRaisesRegex(ValueError, "--active-login"):
            onboarding.initialize(self.home / "other", peer=[], worker=["node-a"], recover_login=True)
        self.activate()
        with patch.object(collector, "probe") as probe:
            collector.recover(self.config, self.config_path)
            self.config["recover_login"] = True
            with patch("platform.system", return_value="Darwin"):
                collector.recover(self.config, self.config_path)
            # The receiver's in-memory copy cannot override a disabled or changed roster.
            for change in (dict(recover_login=False), dict(login_pool="other"), dict(workers=[])):
                self.config_path.write_text(json.dumps(self.config | change))
                collector.run(self.config, self.config_path, watch=False, recovery=True)
            self.config_path.write_text(json.dumps(self.config))
            self.config_path.chmod(0o644)
            collector.run(self.config, self.config_path, watch=False, recovery=True)
            self.config_path.chmod(0o600)
            self.assertFalse(self.path.exists())
            self.path.write_text("{}\n")
            self.path.chmod(0o600)
            collector.run(self.config, self.config_path, watch=False, recovery=True)
            self.assertEqual(self.path.read_text(), "{}\n")
            probe.assert_not_called()

    def test_receiver_fallback_is_opt_in_and_survives_a_busy_collector(self):
        from tools.dispatcher import bundled_skill, peer
        self.activate(recover_login=True)
        with (patch.object(peer.os, "umask"), patch.object(peer.mesh, "Mesh") as network,
              patch.object(peer, "Destination"), patch.object(peer, "LocalRoutes"),
              patch.object(bundled_skill, "reconcile"), patch.object(peer.threading, "Thread") as start):
            network.return_value.name = "node-a"
            network.return_value.workers = {"node-a"}
            for enabled in (False, True):
                start.reset_mock()
                config = self.config | {"recover_login": enabled}
                self.config_path.write_text(json.dumps(config))
                peer.serve(config, self.home, config_path=self.config_path)
                calls = [call.kwargs for call in start.call_args_list if call.kwargs["target"] is collector.recover]
                expected = [dict(target=collector.recover, args=(config, self.config_path), daemon=True)]
                self.assertEqual(calls, expected if enabled else [])
        with (patch.object(collector, "run", side_effect=[ValueError("busy"), 0]) as attempt,
              patch.object(collector.time, "sleep", side_effect=[None, KeyboardInterrupt])):
            with self.assertRaises(KeyboardInterrupt):
                collector.recover(self.config, self.config_path)
            self.assertEqual(attempt.call_count, 2)
            attempt.assert_called_with(self.config, self.config_path, watch=False, recovery=True)

    def test_active_login_updates_without_relabeling_pools_or_inventing_slots(self):
        self.activate()
        result = self.invoke()
        self.assertIsNone(result["provider_slots"])
        self.assertEqual(result["local_limit"], 6)
        self.assertNotIn("slots", json.loads(self.path.read_text())["pools"]["pool-a"])
        row = meter.configured(self.config, "pool-a", 90, include_quota=True)
        self.assertEqual((row["free"], row["local_limit"], row["provider_slots"]), (6, 6, None))
        self.assertEqual((row["quota_pct"], row["until"]), (90, row["at"] + 90))
        job = orders.resolve(dict(authorization="fixture"), self.config, time.time())
        self.replies["account/read"]["account"]["email"] = "private-new"
        self.replies["model/list"]["data"].append(dict(model="sample-12"))
        self.window.update(usedPercent=31)
        self.assertTrue(self.invoke()["ok"])
        self.assertNotIn("private", self.path.read_text())
        row = meter.configured(self.config, "pool-a", 90, include_quota=True)
        self.assertEqual((row["model"], row["quota_pct"]), ("sample-12", 69))
        self.assertEqual(orders.resolve(job, self.config, time.time())["model"], "sample-2")
        report = doctor.Report()
        doctor.providers(report, self.config, self.config["node"], {"codex"})
        self.assertIn("Local limit 6, provider slots unknown", str(report.data))

    def test_active_login_blocks_until_current_quota_and_login_are_verified(self):
        self.activate()
        with self.assertRaisesRegex(meter.PoolUnavailable, "rally collect"):
            meter.configured(self.config, "pool-a", 90)
        self.bucket["secondary"] = dict(usedPercent=100, resetsAt=time.time() + 120)
        self.assertFalse(self.invoke()["ok"])
        with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted") as exc:
            meter.configured(self.config, "pool-a", 90, include_quota=True)
        self.assertEqual(exc.exception.quota["quota_pct"], 0)
        self.bucket.pop("secondary")
        with patch.dict(self.replies["account/rateLimits/read"], ordinaryUsageAllowed=False):
            self.assertFalse(self.invoke()["ok"])
            with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted"):
                meter.configured(self.config, "pool-a", 90)
        self.config["provider_ttl"] = 35
        at = self.invoke()["observed_at"]
        for now in (at - 1, at + 35, at + 91):
            with self.subTest(now=now), self.assertRaisesRegex(meter.PoolUnavailable, "stale"):
                meter.configured(self.config, "pool-a", 90, now=now)
            with self.assertRaisesRegex(ValueError, "stale"):
                orders.resolve(dict(harness="codex", authorization="fixture"), self.config, now)
        with patch.dict(self.window, resetsAt=at - 1):
            self.assertFalse(self.invoke()["ok"])
            with self.assertRaisesRegex(meter.PoolUnavailable, "not verified"):
                meter.configured(self.config, "pool-a", 90)
        self.assertTrue(self.invoke()["ok"])
        with patch.dict(self.replies, {"account/read": {"account": None}}):
            self.assertFalse(self.invoke()["ok"])
            with self.assertRaisesRegex(ValueError, "signed out"):
                orders.resolve(dict(harness="codex", authorization="fixture"), self.config, time.time())
        self.assertTrue(self.invoke()["ok"])

    def test_active_login_and_other_harnesses_keep_separate_meters(self):
        self.activate()
        external = self.home / "measured.json"
        self.config.update(pool_cache=str(external), shares={"pool-b": {"node-a": 1}})
        self.config["node"]["pools"]["pi"] = "pool-b"
        self.assertTrue(self.invoke()["ok"])
        self.assertEqual(orders.resolve(dict(harness="codex", authorization="fixture"), self.config, time.time())["model"], "sample-2")
        now = time.time()
        other = dict(harness="pi", model="sample-b", model_verified=True, auth_verified=True,
                     provider="fixture", status="ok", slots=3, windows=[])
        previous = dict(harness="codex", model="sample-88", model_verified=True)
        external.write_text(json.dumps(dict(observed_at=now, best_models=dict(codex="sample-99"),
                                            pools={"pool-b": other, "pool-c": previous})))
        self.assertEqual(orders.resolve(dict(harness="codex", authorization="fixture"), self.config, time.time())["model"], "sample-2")
        with self.assertRaisesRegex(ValueError, "shares"):
            meter.configured(dict(self.config, shares={"pool-a": {"node-a": 1}}), "pool-a", 90)
        self.replies["account/read"]["account"] = None
        self.assertFalse(self.invoke()["ok"])
        with self.assertRaisesRegex(ValueError, "signed out"):
            orders.resolve(dict(harness="codex", authorization="fixture"), self.config, time.time())
        self.assertEqual(orders.resolve(dict(harness="pi", authorization="fixture"), self.config, time.time())["model"], "sample-b")
        self.assertEqual(meter.configured(self.config, "pool-b", 90)["free"], 3)

    def test_only_private_active_observations_are_accepted(self):
        self.activate()
        self.assertTrue(self.invoke()["ok"])
        baseline = json.loads(self.path.read_text())
        row = baseline["pools"]["pool-a"]
        for change in (dict(source=collector.SOURCE), dict(pools={"pool-a": row | dict(slots=12)}),
                       dict(pools={"pool-a": row, "pool-b": row}), dict(pools={"pool-a": row | dict(windows=[])})):
            self.path.write_text(json.dumps(baseline | change) + "\n")
            with self.subTest(change=change), self.assertRaisesRegex(meter.PoolUnavailable, "not verified"):
                meter.configured(self.config, "pool-a", 90)
        self.path.write_text(json.dumps(baseline) + "\n")
        self.path.chmod(0o644)
        with self.assertRaisesRegex(meter.PoolUnavailable, "not verified"):
            meter.configured(self.config, "pool-a", 90)

    def test_measurement_exit_is_healthy_only_for_a_verified_reading(self):
        self.activate()
        row = dict(harness=collector.HARNESS, auth_state="signed_in", auth_verified=True,
                   model_verified=True, model="sample", status="exhausted",
                   windows=[dict(status="exhausted", pct_remaining=0, resets_at=time.time()+900)])
        with contextlib.redirect_stdout(StringIO()) as out, patch.object(collector, "probe", return_value=row):
            self.assertEqual(collector.run(self.config, self.config_path, watch=False, measurement=True), 0)
        self.assertFalse(json.loads(out.getvalue())["ok"])
        with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted"):
            meter.configured(self.config, "pool-a", 90)
        with contextlib.redirect_stdout(StringIO()), patch.object(collector, "probe", side_effect=ValueError()):
            self.assertEqual(collector.run(self.config, self.config_path, watch=False, measurement=True), 1)

    def hold_collector_lock(self):
        lock = os.open(self.home, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock

    def test_scheduled_reading_waits_for_recovery_then_measures_under_the_lock(self):
        self.activate(recover_login=True)
        lock = self.hold_collector_lock()

        def measure(directory):
            self.assertEqual(directory, self.home)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return dict(harness=collector.HARNESS, auth_state="signed_in", auth_verified=True,
                        model_verified=True, model="sample", status="exhausted",
                        windows=[dict(status="exhausted", pct_remaining=0, resets_at=time.time()+900)])

        with (patch.object(time, "sleep", side_effect=lambda _: fcntl.flock(lock, fcntl.LOCK_UN)) as wait,
              patch.object(collector, "probe", side_effect=measure) as probe,
              contextlib.redirect_stdout(StringIO()) as out):
            self.assertEqual(collector.run(self.config, self.config_path, watch=False, measurement=True), 0)
        wait.assert_called_once()
        probe.assert_called_once()
        result = json.loads(out.getvalue())
        self.assertTrue(result["measured"])
        self.assertFalse(result["ok"])
        with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted"):
            meter.configured(self.config, "pool-a", 90)

    def test_scheduled_wait_is_bounded_and_never_reports_a_previous_success(self):
        self.activate(recover_login=True)
        self.assertTrue(self.invoke()["ok"])
        earlier = self.path.read_bytes()
        with (collector.refresh.locked(self.home), patch.object(collector, "probe") as probe,
              patch.object(time, "sleep") as wait, contextlib.redirect_stdout(StringIO()) as out):
            for options in (dict(watch=False), dict(watch=True), dict(watch=False, recovery=True)):
                with self.assertRaisesRegex(ValueError, "Another collector"):
                    collector.run(self.config, self.config_path, **options)
            wait.assert_not_called()
            with (patch.object(time, "monotonic", side_effect=[0, 0, 60]),
                  self.assertRaisesRegex(ValueError, "Another collector")):
                collector.run(self.config, self.config_path, watch=False, measurement=True)
            wait.assert_called_once()
            probe.assert_not_called()
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(self.path.read_bytes(), earlier)

    def test_scheduled_wait_rechecks_the_saved_roster_before_probing(self):
        self.activate(recover_login=True)
        lock = self.hold_collector_lock()

        def change(_):
            self.config_path.write_text(json.dumps(dict(self.config, recover_login=False)))
            fcntl.flock(lock, fcntl.LOCK_UN)

        with (patch.object(time, "sleep", side_effect=change), patch.object(collector, "probe") as probe,
              self.assertRaisesRegex(ValueError, "roster changed")):
            collector.run(self.config, self.config_path, watch=False, measurement=True)
        probe.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_scheduled_wait_rechecks_directory_permissions(self):
        self.activate(recover_login=True)
        lock = self.hold_collector_lock()

        def change(_):
            self.home.chmod(0o755)
            fcntl.flock(lock, fcntl.LOCK_UN)

        with (patch.object(time, "sleep", side_effect=change), patch.object(collector, "probe") as probe,
              self.assertRaisesRegex(ValueError, "directory changed")):
            collector.run(self.config, self.config_path, watch=False, measurement=True)
        probe.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_demand_refresh_joins_bursts_and_preserves_siblings_and_host_age(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        self.activate(recover_login=True)
        now = time.time()
        sibling = dict(id="pool-b", free=1)
        sample = dict(pools={"pool-b": sibling}, at=now-17, unavailable_pools=[dict(id="pool-a")])
        original = dict(samples={"node-a": sample})
        wake, started, release = threading.Event(), threading.Event(), threading.Event()
        refresh = collector.DemandRefresh(self.config, self.config_path, wake)

        def probe(_):
            started.set()
            release.wait(4)
            return dict(harness=collector.HARNESS, auth_state="signed_in", auth_verified=True,
                        model_verified=True, model="sample", status="ok",
                        windows=[dict(status="ok", pct_remaining=70, resets_at=now+900)])

        with patch.object(collector, "probe", side_effect=probe) as checks, ThreadPoolExecutor(6) as executor:
            callers = [executor.submit(refresh.snapshot, original, "node-a", timeout=4) for _ in range(6)]
            self.assertTrue(started.wait(2))
            pending = refresh.snapshot(original, "node-a", timeout=0)["samples"]["node-a"]
            self.assertIn("refresh pending", pending["unavailable_pools"][0]["reason"])
            release.set()
            for caller in callers:
                latest = caller.result()["samples"]["node-a"]
                self.assertEqual(latest["pools"]["pool-a"]["quota_pct"], 70)
                self.assertEqual(latest["pools"]["pool-b"], sibling)
                self.assertEqual(latest["at"], now-17)
                self.assertEqual(latest["unavailable_pools"], [])
            self.assertTrue(wake.wait(1))
            refresh.snapshot(original, "node-a")
            self.assertEqual(checks.call_count, 1)
        self.assertNotIn("pool-a", sample["pools"])

    def test_publication_between_first_read_and_join_is_seen_during_cooldown(self):
        import threading

        self.activate(recover_login=True)
        refresh = collector.DemandRefresh(self.config, self.config_path, threading.Event())
        original_join = refresh._join
        report = dict(samples={"node-a": dict(pools={})})

        def complete_then_join():
            # A different caller publishes before this caller acquires the lock.
            self.assertTrue(refresh.collect())
            refresh.retry = time.monotonic() + 5
            return original_join()

        row = dict(harness=collector.HARNESS, auth_state="signed_in", auth_verified=True,
                   model_verified=True, model="sample", status="ok",
                   windows=[dict(status="ok", pct_remaining=70, resets_at=time.time()+900)])
        with (patch.object(refresh, "_join", side_effect=complete_then_join),
              patch.object(collector, "probe", return_value=row) as probe):
            sample = refresh.snapshot(report, "node-a", timeout=0)["samples"]["node-a"]
        self.assertEqual(sample["unavailable_pools"], [])
        self.assertEqual(sample["pools"]["pool-a"]["quota_pct"], 70)
        self.assertEqual(sample["provider_refresh_after"], {})
        self.assertEqual(probe.call_count, 1)

    def test_failed_refresh_waits_and_never_reuses_an_old_allowance(self):
        import threading

        self.activate(recover_login=True)
        wake = threading.Event()
        refresh = collector.DemandRefresh(self.config, self.config_path, wake)
        report = dict(samples={"node-a": dict(pools={"pool-a": dict(free=2)})})
        with patch.object(collector, "probe", side_effect=collector.LoginChanged("private")) as checks:
            for _ in range(3):
                latest = refresh.snapshot(report, "node-a")["samples"]["node-a"]
                self.assertFalse(latest["pools"])
                self.assertIn("login changed", latest["unavailable_pools"][0]["reason"])
                self.assertGreater(latest["provider_refresh_after"][collector.HARNESS], time.time())
                self.assertNotIn("private", json.dumps(latest))
            self.assertEqual(checks.call_count, 1)
