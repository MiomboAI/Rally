"""Transactional ownership, live evidence and retry budgets."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

from tools.dispatcher.engine import Engine
from tools.dispatcher.placement import rank
from tools.dispatcher.routes import Routes
from tools.dispatcher.store import Store


NODE = dict(role="worker", os="Linux", light_only=False, slots=2, ttl=30, reserve_mib=64,
            max_mib=4096, max_load=4, pool="pool-a")
SAMPLE = dict(os="Linux", sessions=[], load=1, available_mib=8000, at=100,
              pool=dict(id="pool-a", verified=True, free=1, at=100))
JOB = dict(targets=["host-a", "host-b"], project="sample", kind="compile", heavy=True,
           mib=1024, replayable=True)


class DispatchStoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state"
        self.now = 100
        self.store = self.connect()
        self.addCleanup(self.store.db.close)
        self.nodes = {key: NODE for key in JOB["targets"]}
        self.samples = {key: SAMPLE for key in self.nodes}

    def connect(self):
        return Store(self.path, lambda: self.now)

    def reserve(self, task):
        return self.store.reserve(task, self.nodes, self.samples)

    def test_atomic_pool_and_slot_reservations(self):
        self.assertEqual(self.store.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        tasks = [self.store.submit(JOB) for _ in range(6)]

        def compete(task):
            db = self.connect()
            try:
                return db.reserve(task, self.nodes, self.samples)
            finally:
                db.db.close()

        with ThreadPoolExecutor(max_workers=6) as threads:
            self.assertEqual(sum(bool(a) for a in threads.map(compete, tasks)), 1)
        self.assertEqual(len(self.store.active()), 1)
        self.assertEqual(len(self.store.queue()), 5)
        self.assertIn("pool exhausted", self.store.queue()[0]["why"])

    def test_synthetic_capacity_shares_the_worker_clock(self):
        sample = dict(SAMPLE, at=102, pool=dict(SAMPLE["pool"], at=102))
        self.assertEqual(rank(JOB, self.nodes, {"host-a": sample}, [], [], 100)[0], ["host-a"])

    def test_invalid_observations_and_policy(self):
        for patch in [dict(at=50), dict(at=221), dict(available_mib=None), dict(load=float("nan")),
                      dict(sessions=None), dict(pool=None), dict(pool=dict(SAMPLE["pool"], verified=1)),
                      dict(available_mib=1040), dict(sessions=["one", "two"])]:
            self.assertFalse(rank(JOB, self.nodes, {"host-a": SAMPLE | patch}, [], [], 100)[0])
        for patch in [dict(role="desk"), dict(light_only=True), dict(deny=["compile"])]:
            self.assertFalse(rank(JOB, {"host-a": NODE | patch}, self.samples, [], [], 100)[0])
        self.assertFalse(rank(dict(JOB, heavy=False), {"host-a": dict(NODE, os="Darwin")},
                              {"host-a": dict(SAMPLE, os="Darwin", sessions=["user"])}, [], [], 100)[0])

    def test_fence_effect_and_backoff(self):
        task = self.store.submit(JOB)
        first = self.reserve(task)
        self.assertTrue(self.store.claim(first, "publish"))
        self.assertTrue(self.store.acknowledge(first, "publish", "receipt"))
        self.assertTrue(self.store.checkpoint(first, "a" * 40))
        self.assertTrue(self.store.finish(first, failure="oom"))
        self.assertIsNone(self.reserve(task))
        self.now += 3
        second = self.reserve(task)
        self.assertEqual(second["mib"], 2048)
        self.assertNotEqual(second["machine"], first["machine"])
        self.assertFalse(self.store.claim(second, "publish"))
        self.assertFalse(self.store.finish(first, result="late"))
        self.assertFalse(self.store.checkpoint(first, "b" * 40))
        self.assertTrue(self.store.finish(second, result="ok"))
        self.assertFalse(self.store.finish(second, result="dup"))
        self.assertEqual(self.store.get(task)["result"], "ok")

    def test_budget_and_repeated_failure(self):
        for failures in (["transient", "transient"], ["transient", "lost", "oom"]):
            task = self.store.submit(JOB)
            for reason in failures:
                attempt = self.reserve(task)
                self.store.checkpoint(attempt, "a" * 40)
                self.store.finish(attempt, failure=reason)
                self.now += 6
            self.assertEqual(self.store.get(task)["state"], "failed")

    def test_cancellation_reserves_until_exit(self):
        task = self.store.submit(JOB)
        attempt = self.reserve(task)
        self.assertTrue(self.store.cancel(task))
        self.assertFalse(self.store.finish(attempt, result="late"))
        self.assertTrue(self.store.active())
        self.store.retired(attempt)
        self.assertFalse(self.store.active())

    def test_no_blind_retry(self):
        for job in (JOB, dict(JOB, replayable=False)):
            task = self.store.submit(job)
            attempt = self.reserve(task)
            self.store.finish(attempt, failure="lost")
            self.assertEqual(self.store.get(task)["state"], "failed")
        task = self.store.submit(JOB)
        attempt = self.reserve(task)
        self.store.claim(attempt, "post")
        self.store.finish(attempt, failure="lost")
        self.assertEqual(self.store.get(task)["state"], "held")


class AdvisoryProbeTests(unittest.TestCase):
    """A healthy desktop is advisory; a silent one is unreachable. Never merge them."""

    def routes(self, reply):
        config = dict(desk_name="desk", nodes={
            "desktop": dict(role="probe", os="Darwin", light_only=True, slots=1, ttl=90)})
        routes = Routes(config)
        routes.request = reply
        return routes

    def test_healthy_desktop_is_advisory_not_failed(self):
        sample = self.routes(lambda *a, **k: dict(
            worker="desktop", os="Darwin", at=100, sessions=[], load=0,
            available_mib=8000, local_free=1)).sample("desktop")
        self.assertTrue(sample["advisory"])
        self.assertEqual(sample["launcher"], "none")
        self.assertEqual(sample["error"], "advisory only, no supervised launcher")
        self.assertNotIn("unreachable", sample)

    def test_silent_desktop_is_unreachable_not_advisory(self):
        import subprocess
        def timeout(*a, **k):
            raise subprocess.TimeoutExpired("probe", 60)
        sample = self.routes(timeout).sample("desktop")
        self.assertTrue(sample["unreachable"])
        self.assertIn("timed out", sample["error"])
        self.assertNotIn("advisory", sample)

    def test_local_inspection_never_assigns_a_desktop_pool(self):
        sample = self.routes(lambda *a, **k: dict(
            worker="desktop", os="Darwin", at=100, sessions=[], load=0,
            session_policy="protect-all", available_mib=8000, local_free=1)).sample("desktop", local=True)
        self.assertTrue(sample["advisory"])
        self.assertNotIn("pool", sample)


class ObserveCircuitBreakerTests(unittest.TestCase):
    """One transport failure per machine per cycle; evidence errors stay per-attempt."""

    def test_unreachable_machine_probed_once_per_cycle(self):
        attempts = [dict(run=f"run-{i}", machine="host-a") for i in range(3)]
        attempts.append(dict(run="run-b", machine="host-b"))
        notes = []

        class Store:
            def active(self):
                return attempts

            def note(self, attempt, error):
                notes.append((attempt["run"], error))

        with tempfile.TemporaryDirectory() as directory:
            engine = Engine(Store(), None, Path(directory))
            probed = []

            def observe(attempt):
                probed.append(attempt["run"])
                if attempt["machine"] == "host-a":
                    raise RuntimeError("command failed rc=1: PROXY_FAIL")

            engine.observe = observe
            errors = {}
            engine.observe_active(errors, lambda: None)
        self.assertEqual(probed, ["run-0", "run-b"])
        self.assertEqual(sorted(errors), ["run-0", "run-1", "run-2"])
        self.assertEqual(len(notes), 3)
        self.assertTrue(all("PROXY_FAIL" in error for error in errors.values()))

    def test_evidence_error_does_not_break_circuit(self):
        attempts = [dict(run=f"run-{i}", machine="host-a") for i in range(2)]

        class Store:
            def active(self):
                return attempts

            def note(self, attempt, error):
                pass

        with tempfile.TemporaryDirectory() as directory:
            engine = Engine(Store(), None, Path(directory))
            probed = []

            def observe(attempt):
                probed.append(attempt["run"])
                raise ValueError("worker outcome unknown")

            engine.observe = observe
            engine.observe_active({}, lambda: None)
        self.assertEqual(probed, ["run-0", "run-1"])
