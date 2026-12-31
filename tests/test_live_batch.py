"""Joint automatic placement through real sender outboxes and disposable receivers."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import patch

from tests import test_workflow
from tools.dispatcher import batch_plan, client, mailbox, peer, preflight, workflow_batch


class LiveWorkflow(unittest.TestCase):
    dispatch = test_workflow.WorkflowTests.dispatch
    git = test_workflow.WorkflowTests.git
    baseline = test_workflow.WorkflowTests.baseline

    def setUp(self):
        test_workflow.WorkflowTests.setUp(self)
        self.network.members["node-c"] = "worker-c"
        self.network.workers = frozenset(("node-a", "node-c"))
        self.plan["steps"].append(dict(id="service", kind="coding", task="Second private assignment"))
        root = self.home / "another-worker"
        root.mkdir()
        self.other = peer.Destination(deepcopy(self.worker.config), "node-c", root, object())
        self.samples["node-c"] = dict(deepcopy(self.samples["node-a"]), worker="node-c")
        self.other.report = dict(samples=self.samples)
        self.events = []
        self.network.call = self.deliver
        self.network.gather = lambda hint: {
            name: self.network.query(name, hint) for name in sorted(self.network.workers)}

    def deliver(self, name, message):
        self.events.append((name, message))
        destination = {"node-a": self.worker, "node-c": self.other}[name]
        return destination.accept("node-b", message)

    def test_both_workers_receive_exactly_one_automatic_order(self):
        # Both ordinary independent queries would pick the alphabetically first idle machine.
        result = self.dispatch("start")
        steps = result["steps"]
        self.assertEqual([r["worker"] for r in steps], ["node-a", "node-c"], steps)
        self.assertEqual([r["state"] for r in steps], ["queued", "queued"])
        self.assertEqual(len({r["task"] for r in steps}), 2)
        probes = [m for _, m in self.events if m["body"]["action"] == "load"]
        self.assertEqual(len(probes), 4)
        self.assertNotIn("private assignment", json.dumps(probes))
        self.assertNotIn("Update app", json.dumps(probes))
        for name, m in self.events:
            if m["body"]["action"] == "submit":
                self.assertTrue(m["automatic"])
                self.assertEqual(m["body"]["target"], name)
                for field in ("model", "harness", "fast", "effort", "base_commit"):
                    self.assertEqual(m["body"][field], self.plan[field])
                with mailbox.directory(self.sender) as fd:
                    original = mailbox.read(fd, m["request"] + ".order", mailbox.MAX_REQUEST)
                    self.assertNotIn("target", original)
        self.assertEqual(client.pending(self.sender), [])
        with patch.object(batch_plan, "compare", side_effect=AssertionError("already bound")):
            self.assertEqual(self.dispatch()["steps"], steps)

    def test_explicit_pin_and_excess_work_keep_normal_queue_behavior(self):
        self.plan["target"] = "node-c"
        with patch.object(batch_plan, "compare", side_effect=AssertionError("user pin")):
            result = self.dispatch("start")
        self.assertEqual([r["worker"] for r in result["steps"]], ["node-c", "node-c"])
        self.assertEqual(len({r["task"] for r in result["steps"]}), 2)
        self.assertFalse(any(m.get("automatic") for _, m in self.events))

    def test_live_plan_ignores_preview_and_rechecks_incompatible_sites(self):
        self.assertTrue(self.dispatch("preview")["advisory_plan"]["ready"])
        self.samples["node-c"]["load"] = 100
        result = self.dispatch("start")
        self.assertEqual([r["worker"] for r in result["steps"]], ["node-a", "node-a"])

    def test_concurrent_submit_and_lost_response_never_replan_a_saved_route(self):
        def lose(name, message):
            reply = self.deliver(name, message)
            if name == "node-c" and message["body"]["action"] == "submit":
                raise TimeoutError()
            return reply

        with patch.object(self.network, "call", lose):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(self.dispatch, ("start", "start")))
        self.assertEqual(results[0]["steps"][0]["task"], results[1]["steps"][0]["task"])
        self.assertTrue(all(r["steps"][1]["state"] == "pending" for r in results), results)
        self.samples["node-c"]["load"] = 2
        with patch.object(batch_plan, "compare", side_effect=AssertionError("recover only")):
            result = self.dispatch()
        latter = result["steps"][1]
        self.assertEqual(latter["worker"], "node-c")
        self.assertEqual(latter["state"], "queued")
        sent = {(name, m["request"]) for name, m in self.events if m["body"]["action"] == "submit"}
        self.assertEqual(len(sent), 2)
        self.assertEqual(self.dispatch()["steps"][1]["task"], latter["task"])

    def test_outbox_does_not_race_workflow_during_first_load_query(self):
        gather = self.network.gather
        observed = []

        def retry(hint):
            key = hint["request"]
            observed.append(client.send(self.network, self.sender, key, None))
            return gather(hint)

        with patch.object(self.network, "gather", retry):
            rows = self.dispatch("start")["steps"]
        self.assertEqual([r["worker"] for r in rows], ["node-a", "node-c"])
        self.assertEqual(len(observed), 2)
        self.assertTrue(all(r.get("pending") and r["blocker"] == "workflow placement in progress"
                            for r in observed))
        self.assertEqual(client.pending(self.sender), [])

    def test_optional_planner_failure_preserves_delivery(self):
        with patch.object(batch_plan, "compare", side_effect=ValueError("unusable projection")):
            rows = self.dispatch("start")["steps"]
        self.assertEqual([r["state"] for r in rows], ["queued", "queued"])

    def test_preferences_expire_on_each_steps_own_probe(self):
        order = dict(self.order)
        del order["target"]
        hint = preflight.hint(self.key, "", order)
        load = self.network.gather(hint)
        for mutations in (dict(load=99), dict(probe_until=time.time()-1), dict(project_available=False),
                          dict(spare_mib=12), dict(order_mib=2048), dict(occupied=2), dict(unreachable=True)):
            with self.subTest(mutations=mutations):
                group = workflow_batch.Batch(["first", "second"])
                self.assertEqual(list(group.candidates("first", load, order, 0)), ["node-a"])
                changed = dict(load)
                changed["node-c"] = dict(changed["node-c"], **mutations)
                fallback = group.candidates("second", changed, order, 0)
                self.assertEqual(preflight.placement(fallback, order)["target"], "node-a")
                self.assertIs(group.candidates("other", load, order, 0), load)

    def test_stale_probes_cannot_win_by_falling_back_to_ordinary_ranking(self):
        def expired(hint):
            return {k: dict(self.network.query(k, hint), probe_until=time.time() - 1)
                    for k in self.network.workers}
        self.network.gather = expired
        pending = self.dispatch("start")["steps"]
        self.assertTrue(all(r.get("reason_codes") == ["probe"] for r in pending), pending)
        self.assertFalse(any(m["body"]["action"] == "submit" for _, m in self.events))
        for key in client.pending(self.sender):
            retry = client.send(self.network, self.sender, key, None)
            self.assertEqual(retry["reason_codes"], ["probe"])
        self.assertFalse(any(m["body"]["action"] == "submit" for _, m in self.events))

    def test_only_the_expired_provider_is_rechecked_once_with_the_same_private_hint(self):
        order = dict(self.order)
        del order["target"]
        hint = preflight.hint(self.key, "", order)
        previous = self.network.gather(hint)
        stale = deepcopy(previous)
        stale["node-a"]["pools"][0]["quota_until"] = time.time() - 1
        with patch.object(self.network, "gather", return_value=stale):
            replacement = dict(previous["node-a"], project_available=False)
            with patch.object(self.network, "query", return_value=replacement) as read:
                checked = preflight.probe(self.network, hint, order)
                read.assert_called_once_with("node-a", hint)
                self.assertNotIn("task", hint["body"])
                self.assertIs(checked["node-a"], replacement)
                self.assertEqual(preflight.placement(checked, order)["target"], "node-c")
            with patch.object(self.network, "query", return_value=stale["node-a"]) as read:
                checked = preflight.probe(self.network, hint, order)
                read.assert_called_once_with("node-a", hint)
                self.assertEqual(preflight.placement(checked, order)["target"], "node-c")
            with patch.object(self.network, "query", return_value=previous["node-a"]) as read:
                checked = preflight.probe(self.network, hint, order)
                read.assert_called_once_with("node-a", hint)
                self.assertTrue(preflight.assess(checked, order)["workers"]["node-a"]["ready"])

    def test_pinned_preview_rejoins_a_running_check_without_rechecking_other_providers(self):
        first = self.network.gather(preflight.hint(self.key, "", self.order))["node-a"]
        checking = dict(first, pools=[], provider_blockers={self.order["harness"]: "active login refresh pending"})
        with patch.object(self.network, "query", side_effect=[checking, first]) as read:
            result = preflight.inspect(self.network, self.sender, self.key, self.order)
            self.assertTrue(result["ready"])
            self.assertEqual(read.call_count, 2)
            self.assertEqual(read.call_args_list[0], read.call_args_list[1])
        unrelated = dict(first, provider_blockers={"other": "active login refresh pending"})
        with patch.object(self.network, "query", return_value=unrelated) as read:
            preflight.inspect(self.network, self.sender, self.key, self.order)
            self.assertEqual(read.call_count, 1)

    def test_expired_provider_evidence_never_outranks_a_live_worker(self):
        order = dict(self.order)
        del order["target"]
        query = self.network.gather(preflight.hint(self.key, "", order))
        for key in ("valid_until", "quota_until"):
            for deadline in (None, False, 0, time.time() - 1):
                with self.subTest(key=key, deadline=deadline):
                    stale = deepcopy(query)
                    stale["node-a"]["pools"][0][key] = deadline
                    check = preflight.assess(stale, order)
                    self.assertEqual(check["target"], "node-c")
                    self.assertEqual(check["workers"]["node-a"]["reason_codes"], ["provider_unknown"])
                    self.assertFalse(check["workers"]["node-a"]["ready"])
