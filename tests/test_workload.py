"""Use only bounded, comparable final measurements in placement."""
import json
import unittest

from tests.test_batch_plan import machine
from tests import test_pressure
from tools.dispatcher import batch_plan, cli_views, preflight, scope, workload


class MemoryHistory(unittest.TestCase):
    setUp = test_pressure.PressureTests.setUp
    reserve = test_pressure.PressureTests.reserve

    def finish(self, peak=192, failure=None, **patch):
        job = dict(self.job, kind="coding", mib=512, heavy=False, replayable=False)
        task = self.store.submit(job)
        attempt = self.reserve(task)
        unit = scope.unit(attempt["run"])
        data = dict(admitted=True, entered=True, run=attempt["run"], limits=scope.limits(512), ended=self.now,
                    unit=unit, cgroup="/user/" + unit,
                    code=137 if failure else 0, peak_bytes=peak * scope.MIB, memory_events=dict(oom_kill=int(bool(failure))),
                    output="private") | patch
        self.store.finish(attempt, failure=failure, evidence=data)

    def test_confidence_comparability_and_private_projection(self):
        def read():
            return workload.observe(self.store.db, {}, 512, self.now)

        self.finish(failure="oom")
        self.finish(failure="oom")
        self.finish(run="wrong")
        self.finish(limits=scope.limits(1024))
        self.finish(limits={"memory.max": 512*scope.MIB})
        self.finish(cgroup="/other")
        self.finish(ended=self.now + 3600)
        self.finish(unit=scope.unit("f"*32))
        self.finish(entered=False)
        self.finish(memory_events={})
        self.finish(memory_events={"oom_kill": False})
        self.finish(ended="yesterday")
        self.finish(failure="lost")
        self.finish()
        self.finish()
        self.assertFalse(read())
        self.finish()
        self.assertEqual(read()["memory_history"], dict(kind="coding", heavy=False, mib=512, observed_at=self.now,
                                                        completed=3, oom=2))
        self.finish()
        self.finish(peak=300)
        counts = read()
        self.assertNotIn("private", json.dumps(counts))
        self.assertEqual(counts["memory_history"]["p90_mib"], 300)
        self.assertFalse(workload.observe(self.store.db, dict(kind="build"), 512, self.now))
        self.assertFalse(workload.observe(self.store.db, dict(heavy=True), 512, self.now))
        self.assertFalse(workload.observe(self.store.db, {}, 1024, self.now))
        self.assertFalse(workload.observe(self.store.db, {}, 512, self.now + workload.MAX_AGE + 1))

    def test_early_completion_counts_once_only_after_a_matched_exit(self):
        for _ in range(4):
            self.finish()
        task = self.store.submit(dict(self.job, kind="coding", mib=512, replayable=False))
        attempt = self.reserve(task)
        run = attempt["run"]
        unit = scope.unit(run)
        proof = dict(run=run, unit=unit, cgroup="/user/" + unit, limits=scope.limits(512),
                     entered=True, admitted=True, answer=42)
        self.store.finish(attempt, evidence=proof, draining=True)
        self.assertFalse(workload.observe(self.store.db, {}, 512, self.now))
        self.store.release(run, dict(ended=self.now, code=137, peak_bytes=512*scope.MIB,
                                     memory_events=dict(oom_kill=1)))
        self.store.release(run, dict(ended=self.now, code=0, peak_bytes=32*scope.MIB,
                                     memory_events=dict(oom_kill=0)))
        summary = workload.observe(self.store.db, {}, 512, self.now)["memory_history"]
        self.assertEqual((summary["completed"], summary["oom"]), (4, 1))
        self.assertEqual(self.store.get(task)["state"], "succeeded")

    def test_malformed_and_mismatched_history_never_affects_scoring(self):
        values = dict(kind="coding", heavy=False, observed_at=self.now, mib=512, completed=6, oom=2, p90_mib=200)
        for changes in (dict(oom=True), dict(oom=-1), dict(oom=300), dict(mib=1024), dict(kind="test"),
                        dict(observed_at=self.now+10), dict(observed_at=self.now-125), dict(heavy=True),
                        dict(completed=2), dict(p90_mib=600), dict(completed=3.5)):
            self.assertFalse(workload.history(dict(memory_history=values | changes), {}, 512, self.now))
        self.assertEqual(workload.penalty(values), 0.25)
        self.assertEqual(workload.penalty(dict(values, oom=1)), 0)

    def test_single_and_batch_agree_and_limits_win(self):
        history = dict(kind="coding", heavy=False, observed_at=self.now, mib=1024, completed=6, oom=2, p90_mib=920)
        rows = {"node-a": machine(memory_history=history), "node-b": machine()}
        def check(target, order, budget):
            preview = preflight.assess(rows, order, now=self.now)
            plan = batch_plan.compare({"sample": (order, preview, rows)}, now=self.now)
            self.assertEqual(preview["target"], target)
            self.assertEqual(plan["jobs"]["sample"]["worker"], target if budget else None)
            self.assertEqual(plan["jobs"]["sample"].get("mib"), budget)
            return preview
        self.assertIn("2/8 out of memory", cli_views.render("preflight", check("node-b", {}, 1024)))
        check("node-a", dict(mib=512), 512)
        rows["node-b"]["spare_mib"] = 500
        check("node-a", {}, 1024)
        rows["node-a"]["spare_mib"] = 500
        self.assertFalse(check("node-b", {}, None)["ready"])
