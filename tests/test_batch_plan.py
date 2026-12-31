"""Independent finite enumeration, resource constraints and real preview boundaries."""
from itertools import product
import json
from pathlib import Path
import random
import tempfile
import time
import unittest

from tools.dispatcher import batch_plan, orders, packing


class PackingTests(unittest.TestCase):
    def test_random_small_instances_match_full_enumeration(self):
        rng = random.Random(42)
        for _ in range(100):
            limits = dict(a=rng.randint(0, 4), b=rng.randint(0, 4), ram=rng.randint(1, 12))
            prices = dict(a=rng.randint(0, 6), b=rng.randint(0, 6))
            choices = {i: [packing.Option(k, rng.randint(-20, 20), ((k, 1), ("ram", rng.randint(1, 4))))
                           for k in prices if rng.random() > 0.2] for i in range(rng.randint(1, 6))}
            best = (0, 0)
            for plan in product(*[[None, *opts] for opts in choices.values()]):
                selected = [o for o in plan if o]
                total = {k: sum(dict(o.needs).get(k, 0) for o in selected) for k in limits}
                if all(total[k] <= n for k, n in limits.items()):
                    cost = sum(o.cost for o in selected)
                    cost += sum(prices[k] * total[k] * (total[k] - 1) // 2 for k in prices)
                    best = min(best, (-len(selected), cost))
            picked, stats = packing.solve(choices, limits, penalties=prices, seconds=3)
            self.assertTrue(stats["optimal"])
            self.assertEqual((-len(picked), stats["cost"]), best)
            self.assertLessEqual(best, (-stats["greedy_count"], stats["greedy_cost"]))

    def test_identical_jobs_with_overlapping_resources_still_need_search(self):
        options = [packing.Option("both", 0, (("a", 1), ("b", 1))),
                   packing.Option("first", 2, (("a", 1),)),
                   packing.Option("second", 3, (("b", 1),))]
        jobs = {n: options for n in range(3)}
        picked, stats = packing.solve(jobs, {"a": 1, "b": 1})
        self.assertTrue(stats["optimal"])
        self.assertEqual(stats["greedy_count"], 1)
        self.assertEqual({option.machine for option in picked.values()}, {"first", "second"})
        self.assertEqual(stats["cost"], 5)

    def test_limits_keep_feasible_incumbent_without_claiming_optimality(self):
        option = packing.Option("a", 11, (("memory", 1),))
        jobs = {n: [option] for n in range(8)}
        for budget in (dict(node_limit=0), dict(seconds=0)):
            result, stats = packing.solve(jobs, {"memory": 3}, **budget)
            self.assertFalse(stats["optimal"])
            self.assertEqual(len(result), 3)
            self.assertEqual(stats["cost"], 33)
        for needs in ((("slot", 0),), (("slot", 1), ("slot", 1)), (("missing", 1),)):
            with self.assertRaises(ValueError):
                packing.solve({"j": [packing.Option("a", 0, needs)]}, {"slot": 1})


def machine(**options):
    row = dict(state="idle", os="Linux", at=time.time(), occupied=0, slots=1, max_load=4, load=1,
               spare_mib=4096, max_mib=4096, order_mib=1024, queued=0, light_only=False, cpu_pct=5,
               pools=[dict(harness=orders.DEFAULT_HARNESS, model="sample", free=4)])
    return dict(row, **options)


class Network:
    config = {}

    def __init__(self):
        self.machines = {"node-a": machine(capabilities=["compiler"]), "node-b": machine(load=2, cpu_pct=40)}
        self.workers = set(self.machines)
        self.calls = []

    def query(self, name, message):
        assert message["body"]["action"] == "load"
        self.calls.append((name, message))
        return self.machines[name]

    def gather(self, message):
        return {name: self.query(name, message) for name in sorted(self.workers)}


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.net = Network()

    def plan(self, *orders_):
        jobs = [dict(project="sample", id=f"j{n}", **spec) for n, spec in enumerate(orders_)]
        result = batch_plan.inspect(self.net, self.home, dict(version=1, jobs=jobs))
        self.assertFalse(result["reserved"])
        self.assertTrue(result["advisory"])
        self.assertFalse(list(self.home.iterdir()))
        self.assertIn("No work was submitted", batch_plan.render(result))
        return result

    def test_scarce_worker_beats_greedy_pins_and_zero_delivery(self):
        for constrained in (dict(requires=["compiler"]), dict(target="node-a")):
            self.net.calls.clear()
            result = self.plan({}, constrained)
            self.assertTrue(result["ready"])
            self.assertEqual(result["solver"]["greedy_count"], 1)
            self.assertEqual(result["solver"]["count"], 2)
            self.assertEqual(result["jobs"]["j0"]["worker"], "node-b")
            self.assertEqual(result["jobs"]["j1"]["worker"], "node-a")
            self.assertNotIn("j0", json.dumps(self.net.calls))
            if "target" in constrained:
                self.assertEqual([n for n, _ in self.net.calls].count("node-b"), 1)

    def test_identical_jobs_share_idle_workers_and_keep_greedy_comparison(self):
        for name in self.net.workers:
            row = machine(slots=32, spare_mib=32768)
            row["pools"][0]["free"] = 32
            self.net.machines[name] = row
        result = self.plan(*[{}] * 32)
        solver = result["solver"]
        self.assertTrue(result["ready"])
        self.assertEqual(set(solver["greedy"].values()), {"node-a"})
        self.assertEqual([v["worker"] for v in result["jobs"].values()].count("node-a"), 16)
        self.assertEqual(solver["greedy_cost"] - solver["cost"], (10000 // 32) * 16 * 16)
        self.assertTrue(solver["optimal"])
        self.assertEqual(solver["nodes"], 1)
        self.assertEqual(len(self.net.calls), 2)

    def test_spreading_never_overrides_a_pin_or_a_faster_snapshot(self):
        for name in self.net.workers:
            self.net.machines[name] = machine(slots=8, cpu_pct=5)
        result = self.plan({}, dict(target="node-a"))
        self.assertEqual([v["worker"] for v in result["jobs"].values()], ["node-b", "node-a"])
        self.net.machines["node-b"].update(load=3.5, cpu_pct=95)
        result = self.plan({}, {})
        self.assertEqual([v["worker"] for v in result["jobs"].values()], ["node-a", "node-a"])

    def test_budget_floor_is_shared_and_exact_budget_wins(self):
        self.net.machines["node-a"].update(slots=8)
        self.net.config = dict(memory_floor_mib=dict(kinds=dict(build=3072)))
        build = dict(target="node-a", kind="build")
        result = self.plan(build, build)
        self.assertEqual(len(self.net.calls), 1)
        self.assertEqual(result["solver"]["count"], 1)
        self.assertEqual(result["jobs"]["j1"]["blocked"]["node-a"], ["memory"])
        result = self.plan(build, dict(build, mib=1024))
        self.assertTrue(result["ready"])
        self.assertEqual([row["mib"] for row in result["jobs"].values()], [3072, 1024])

    def test_provider_shared_capacity_and_same_worktree(self):
        row = self.net.machines["node-a"]
        row.update(slots=8)
        row["pools"][0].update(free=1)
        row["pools"].append(dict(row["pools"][0]))
        self.assertEqual(self.plan(*[dict(target="node-a")] * 2)["solver"]["count"], 1)
        tree = dict(branch="topic", worktree="build")
        result = self.plan(tree, tree)
        self.assertEqual(result["solver"]["count"], 1)
        self.assertTrue(all("workspace_busy" in v for v in result["jobs"]["j1"]["blocked"].values()))

    def test_no_relaxation_for_stale_busy_model_or_exhausted_pools(self):
        for changes in (dict(load=4), dict(state="unknown"), dict(occupied=1), dict(at=time.time()-120),
                        dict(probe_until=time.time()-1), dict(workspace_blocker="workspace reserved"),
                        dict(pools=[dict(harness=orders.DEFAULT_HARNESS, model="sample", free=0,
                                         blocker="pool exhausted")])):
            self.net.machines["node-a"] = machine(**changes)
            self.assertEqual(self.plan(dict(target="node-a"))["solver"]["count"], 0)
        self.assertEqual(self.plan(dict(model="other"))["solver"]["count"], 0)
        self.assertEqual(self.plan(dict(mib=16384))["solver"]["count"], 0)

    def test_invalid_input_stops_before_any_fleet_query(self):
        for bad in (dict(task="private"), dict(target="absent"), dict(worktree="alone"),
                    dict(mib=0), dict(agents=2), dict(provider="sample", harness=orders.DEFAULT_HARNESS)):
            with self.assertRaises(ValueError):
                self.plan({}, bad)
        self.assertFalse(self.net.calls)
        p = self.home / "input"
        p.write_text('{"jobs": [], "jobs": []}')
        with self.assertRaises(ValueError):
            batch_plan.read(p)
