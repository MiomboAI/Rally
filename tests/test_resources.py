"""Optional worker readings, redaction and admission on synthetic machines."""
from io import StringIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tests.conformance_fixture import deployment
from tools.dispatcher import meter, peer, placement, preflight, resources
from tools.dispatcher.collector import HARNESS, LOGIN_SOURCE
from tools.dispatcher.store import Store


class ResourceReadings(unittest.TestCase):
    def test_linux_cpu_delta_memory_and_stall_time(self):
        def reading(path):
            if path.name == "meminfo":
                return "MemTotal: 8192 kB\nSwapTotal: 4096 kB\nSwapFree: 1024 kB\n"
            if path.name == "memory":
                return "some avg10=3.0 avg60=2.10 avg300=0.0\nfull avg60=1.0\n"
            if path.name == "io":
                raise FileNotFoundError
            return "some avg60=invalid"

        line = "cpu 10 10 20 20 30 0 5 5 1 1\n"
        with patch.object(Path, "open", return_value=StringIO(line)), patch.object(Path, "read_text", reading):
            self.assertEqual(resources.linux((60, 40)), dict(cpu_pct=75, total_mib=8, swap_total_mib=4,
                                                              swap_used_mib=3, memory_pressure_pct=2.1))
        with patch.object(Path, "open", side_effect=OSError), patch.object(Path, "read_text", return_value=""):
            self.assertEqual(resources.linux(None), {})

    def test_desktop_uses_interval_and_omits_unavailable_metrics(self):
        output = ["8388608", "total = 4096.00M used = 12.00M free = 4084.00M",
                  "CPU usage: 100% idle\nCPU usage: 12.1% user, 5.5% sys, 82.4% idle"]
        with patch.object(resources.subprocess, "run", side_effect=[Mock(stdout=value) for value in output]):
            self.assertEqual(resources.darwin(), dict(total_mib=8, swap_total_mib=4096,
                                                      swap_used_mib=12, cpu_pct=17.6))
        with patch.object(resources.subprocess, "run", side_effect=OSError):
            self.assertEqual(resources.darwin(), {})

    def test_projection_skips_raw_and_invalid_values_and_expired_percentages(self):
        sample = dict(cpu_pct=100, total_mib=1024, swap_used_mib=-1, cpu_pressure_pct=101,
                      memory_pressure_pct=float("inf"), io_pressure_pct=True, sessions=["private"])
        self.assertEqual(resources.public_sample(sample), dict(cpu_pct=100, total_mib=1024))
        fields = dict(quota_at=100, quota_until=110, quota_resets_at=150, quota_pct=43)
        self.assertEqual(resources.public_quota(dict(fields, owner="private"), now=105), fields)
        for change in (dict(quota_until=105), dict(quota_pct=True), dict(quota_at=106), dict(quota_pct=101),
                       dict(quota_resets_at=104)):
            with self.subTest(change=change):
                self.assertNotIn("quota_pct", resources.public_quota(fields | change, now=105))

    def test_preferences_use_host_and_order_size_and_only_live_unblocked_quota(self):
        row = dict(cpu_pct=50, occupied=1, slots=2, load=2, max_load=4, spare_mib=4096)
        pool = dict(quota_pct=90, quota_at=100, quota_until=120, quota_resets_at=130, free=1)
        baseline = resources.score(row, [], 2048, now=105)
        self.assertEqual(baseline, 0)
        self.assertEqual(resources.score({}, [], 1024), 0)
        self.assertLess(resources.score(row, [pool], 2048, now=105), baseline)
        self.assertGreater(resources.score(row, [dict(pool, quota_pct=10)], 2048, now=105), baseline)
        for change in (dict(free=0), dict(blocker="busy"), dict(quota_until=105)):
            self.assertEqual(resources.score(row, [pool | change], 2048, now=105), baseline)
        light = resources.score(row, [], 4096)
        self.assertGreater(light, baseline)
        self.assertGreater(resources.score(row, [], 4096, heavy=True), light)
        for key in resources.PERCENTAGES:
            self.assertGreater(resources.score(row | {key: 90}, [], 2048), baseline)


class ResourcePlacement(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config, self.probes = deployment(self.root)
        self.node = self.config["nodes"]["node-a"]
        self.job = self.config["jobs"]["sample"]
        self.probe = self.probes["node-a"]

    def test_desk_prefers_headroom_but_still_enforces_limits(self):
        nodes = {name: self.node for name in self.probes}
        self.job["targets"]["node-b"] = "fixture"
        samples = {"node-a": dict(self.probe, cpu_pct=95, memory_pressure_pct=20),
                   "node-b": dict(self.probe, cpu_pct=30, memory_pressure_pct=5)}
        def ranked():
            return placement.rank(self.job, nodes, samples, [], [], time.time())

        self.assertEqual(ranked()[0], ["node-b", "node-a"])
        for change, reason in ((dict(load=4), "one-minute load"), (dict(available_mib=0), "insufficient memory"),
                               (dict(sessions=["one", "two"]), "session limit")):
            with self.subTest(change=change), patch.dict(samples["node-b"], change):
                names, excluded = ranked()
                self.assertEqual(names, ["node-a"])
                self.assertIn(reason, str(excluded["node-b"]))

    def test_automatic_placement_prefers_remaining_quota_after_admission(self):
        now = time.time()
        pool = dict(harness=HARNESS, model="sample", free=1, quota_pct=90, quota_at=now,
                    quota_until=now+60, quota_resets_at=now+120)
        row = dict(state="idle", occupied=0, slots=4, queued=0, load=0, max_load=4, cpu_pct=10, spare_mib=2048)
        rows = {"node-a": dict(row, pools=[dict(pool, quota_pct=10)]), "node-b": dict(row, pools=[pool])}
        self.assertEqual(preflight.assess(rows, self.job)["target"], "node-b")
        with patch.dict(pool, free=0, blocker="pool exhausted"):
            self.assertEqual(preflight.assess(rows, self.job)["target"], "node-a")
        with patch.dict(rows["node-b"], spare_mib=100):
            self.assertEqual(preflight.assess(rows, self.job)["target"], "node-a")

    def test_shared_login_uses_host_slots_and_fresh_tightest_quota(self):
        path = self.root / "worker.json.login"
        self.node.pop("pool")
        self.node.update(pools={HARNESS: "pool-a"})
        now = time.time()
        windows = [dict(status="ok", pct_remaining=pct, resets_at=now+offset) for pct, offset in [(80, 45), (30, 120)]]
        row = dict(status="ok", harness=HARNESS, model="sample", auth_verified=True, auth_state="signed_in",
                   model_verified=True, windows=windows, account_id="private")
        data = dict(source=LOGIN_SOURCE, observed_at=now, pools={"pool-a": row})
        path.write_text(json.dumps(data) + "\n")
        path.chmod(0o600)
        config = dict(self.config, node=self.node, login_pool="pool-a", login_cache=str(path), pool_cache=str(path))
        self.probe.update(cpu_pct=65, swap_used_mib=12, io_pressure_pct=5)
        with (patch.object(peer.platform, "node", return_value="node-a"),
              patch.object(peer.platform, "system", return_value="Linux"),
              patch.object(peer.LocalRoutes, "recorded", return_value=True),
              patch.object(peer.LocalRoutes, "request", side_effect=lambda *a, **kw: dict(self.probe))):
            routes = peer.LocalRoutes(config, self.root, "node-a")
            samples = {"node-a": routes.sample("node-a")}
            # A measured second harness retains its explicit allocation.
            other = dict(harness="pi", model="sample-b", model_verified=True, auth_verified=True,
                         provider="fixture", status="ok", slots=5, windows=[])
            Path(self.config["pool_cache"]).write_text(json.dumps(dict(observed_at=now, pools={"pool-b": other})))
            mixed = dict(config, pool_cache=self.config["pool_cache"], shares={"pool-b": {"node-a": 1, "node-b": 4}})
            with patch.dict(self.node["pools"], pi="pool-b"):
                observed = peer.LocalRoutes(mixed, self.root, "node-a").sample("node-a")["pools"]
            self.assertEqual(observed["pool-a"]["free"], self.node["slots"])
            self.assertEqual((observed["pool-b"]["free"], observed["pool-b"]["provider_slots"]), (1, 5))
        store = Store(self.root / "store")
        self.addCleanup(store.db.close)

        def snapshot():
            return peer.snapshot(store, "node-a", dict(samples=samples), self.node)

        published = snapshot()
        self.assertNotIn("private", json.dumps(published))
        self.assertEqual(published["cpu_pct"], 65)
        pool, = published["pools"]
        self.assertEqual(pool["quota_pct"], 30)
        self.assertEqual((pool["quota_resets_at"], pool["quota_until"]), (now + 120, now + 45))
        self.assertEqual((pool["free"], pool["local_limit"], pool["provider_slots"]), (2, 2, None))
        with patch.dict(samples["node-a"], sessions=["external"]):
            self.assertEqual(snapshot()["pools"][0]["free"], 1)
        with patch.dict(samples["node-a"], sessions=["external", "other"]):
            busy = snapshot()["pools"][0]
            self.assertEqual(busy["free"], 0)
            self.assertIn("session limit", busy["blocker"])
        with patch.object(store, "clock", return_value=now + 45):
            expired = snapshot()["pools"][0]
            self.assertEqual(expired["free"], 0)
            self.assertIn("expired", expired["blocker"])
            self.assertNotIn("quota_pct", expired)
        with patch.dict(samples["node-a"]["pools"]["pool-a"], at=now - 120):
            stale = snapshot()["pools"][0]
            self.assertIn("stale", stale["blocker"])
            self.assertNotIn("quota_pct", stale)
        for i in range(3):
            task = store.submit(dict(self.job, targets={"node-a": "fixture-" + str(i)}))
            self.assertEqual(store.reserve(task, routes.nodes, samples) is not None, i < 2)
        self.assertIn("session limit", str(store.get(task)["why"]))
        self.assertEqual(snapshot()["pools"][0]["free"], 0)
        with self.assertRaisesRegex(meter.PoolUnavailable, "not verified"):
            meter.configured(config, "pool-a", 90, now=now + 45)
