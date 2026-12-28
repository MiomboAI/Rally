"""Exercise the reference collector against a private, inert stdio fixture."""
import contextlib
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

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
        (release / "tools/fh_run.py").touch(mode=0o700)
        (release / "fh-run").symlink_to("tools/fh_run.py")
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

    def activate(self):
        self.config_path = self.home / "parallel.json"
        with (patch.object(Path, "home", return_value=self.home),
              patch.object(onboarding, "version", return_value="a" * 40),
              patch.object(onboarding.mesh, "tailscale", return_value=dict(Self=device("node-a", "fixture-a")))):
            options = dict(peer=[], worker=["node-a"], active_login=True, harness="codex", pool="pool-a", slots=6)
            for conflict in (dict(dedicated=True), dict(meter=self.path), dict(harness="pi")):
                with self.subTest(conflict=conflict), self.assertRaisesRegex(ValueError, "active-login"):
                    onboarding.initialize(self.config_path, **(options | conflict))
            result = onboarding.initialize(self.config_path, **options)
            self.assertEqual(result["next"], "rally collect --watch")
        self.config = json.loads(self.config_path.read_text())
        self.path = self.home / "parallel.json.login"
        self.assertEqual(self.config["login_cache"], str(self.path))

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
