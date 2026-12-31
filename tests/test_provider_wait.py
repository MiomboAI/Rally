"""Only scoped, current provider observations can explain a wait."""
import json
import time
import unittest
from unittest.mock import patch

from tests import test_queue_management
from tools.dispatcher import cli_views, meter, peer, placement, preflight, provider_wait


class ProviderWait(unittest.TestCase):
    setUp = test_queue_management.QueueManagement.setUp
    send = test_queue_management.QueueManagement.send
    query = test_queue_management.QueueManagement.query
    sample_at = test_queue_management.QueueManagement.sample_at
    store = test_queue_management.QueueManagement.store

    def spent(self):
        now = time.time()
        denied = dict(id="pool-a", harness=self.harness, model="sample", reason="pool exhausted",
                      quota_pct=0, weekly_pct=0, quota_at=now-1, quota_until=now+100,
                      weekly_resets_at=now+500, quota_resets_at=now+500)
        sample = self.sample_at("node-a")
        sample.pop("pool", None)
        sample.update(pools={}, unavailable_pools=[denied])
        return denied

    def test_preview_receipt_reservation_and_status_keep_exact_reset(self):
        denied = self.spent()
        result = self.send(dict(self.body, action="preflight"))
        info = result["workers"]["node-a"]["provider_wait"]
        self.assertFalse(result["ready"])
        self.assertEqual(info, dict(cause="weekly_quota", observed_at=denied["quota_at"],
                                    valid_until=denied["quota_until"], reset_at=denied["weekly_resets_at"]))
        self.assertIn("Proposed (waiting)", cli_views.render("preflight", result))
        self.assertFalse(list(self.home.iterdir()))
        reply = self.send(self.body)
        self.assertEqual(reply["provider_wait"], info)
        store = self.store("node-a")
        worker = self.workers["node-a"]
        self.assertIsNone(store.reserve(reply["id"], {"node-a": worker.config["node"]}, worker.report["samples"]))
        self.assertEqual(self.query("list")["tasks"][0]["provider_wait"], info)
        status = self.query("status", task=reply["id"])
        self.assertEqual(status["task"]["provider_wait"], info)
        self.assertIn("reported reset", cli_views.render("status", status))
        self.assertNotIn("pool-a", json.dumps(status))
        self.assertEqual(provider_wait.public(info, now=info["valid_until"]), {"cause": "stale"})

    def test_expired_quota_is_unknown_not_a_refill_or_a_confirmed_cap(self):
        denied = self.spent()
        denied["quota_until"] = time.time() - 1
        result = self.send(dict(self.body, action="preflight"))["workers"]["node-a"]
        self.assertEqual(result["provider_wait"], dict(cause="stale"))
        self.assertEqual(result["reason_codes"], ["provider_unknown"])
        self.assertFalse(result["ready"])
        self.assertEqual(self.send(self.body)["provider_wait"], dict(cause="stale"))

    def test_scoped_measurement_error_cannot_override_sibling_or_hide_load(self):
        node = self.config["node"]
        node.update(pools={self.harness: "pool-a", "pi": "pool-b"})
        routes = peer.LocalRoutes.__new__(peer.LocalRoutes)
        routes.name = "node-a"
        routes.nodes = {"node-a": node}
        routes.config = self.config
        from unittest.mock import Mock
        routes.releases = Mock()
        denied = self.spent()
        quota = {k: v for k, v in denied.items() if k.startswith(("weekly_", "quota_"))}
        raw = dict(self.sample, worker="node-a", load=11)
        with (patch.object(routes, "request", return_value=raw), patch.object(routes, "recorded", return_value=True),
              patch.object(meter, "configured", side_effect=[
                  meter.PoolUnavailable("pool exhausted", "pool-a", denied, quota=quota),
                  ValueError("provider observation stale or in the future")]) as read):
            sample = routes.sample("node-a")
        self.assertEqual(read.call_count, 2)
        self.assertNotIn("error", sample)
        worker = self.workers["node-a"]
        worker.report = dict(samples={"node-a": sample})
        row = self.send(dict(self.body, action="preflight"))["workers"]["node-a"]
        self.assertEqual(row["reason_codes"], ["load", "provider_limit"])
        self.assertEqual(row["provider_wait"]["cause"], "weekly_quota")
        report = self.query("load")["machines"]["node-a"]
        self.assertEqual(len(report["pools"]), 1)
        self.assertIn("stale", report["provider_blockers"]["pi"])
        info = preflight.assess({"node-a": report}, dict(harness="pi", model="sample"))["workers"]["node-a"]
        self.assertIn("provider_unknown", info["reason_codes"])
        self.assertNotIn("provider_limit", info["reason_codes"])
        self.assertNotIn("pool-b", json.dumps(info))
        self.assertTrue(placement.load_blocker(raw["load"], node["max_load"]))

    def test_mixed_or_unverified_measurements_never_guess_a_reset(self):
        denied = self.spent()
        for damaged in (dict(quota_at=time.time()+1), dict(quota_pct=True), dict(quota_until=0),
                        dict(quota_pct=50), dict(quota_resets_at=-1)):
            self.assertEqual(provider_wait.explain(["pool exhausted"], [denied, denied | damaged]),
                             dict(cause="capped"))
        self.assertEqual(provider_wait.explain(["pool slots full (2/2 reserved)"], [denied]), dict(cause="slots"))
        self.assertEqual(provider_wait.explain(["pool capped"], [denied]), dict(cause="capped"))
        self.assertFalse(provider_wait.public(dict(cause="unknown-private")))
        self.assertEqual(provider_wait.public(dict(cause="slots", email="private", reset_at=300)),
                         dict(cause="slots"))

    def test_refresh_cooldown_is_scoped_short_lived_and_separate_from_retry(self):
        now = time.time()
        sample = dict(provider_refresh_after={self.harness: now+15})
        reasons = ["pool unavailable: active login changed during collection"]
        expected = dict(cause="login_changed", refresh_after=now+15)
        wait = provider_wait.queued(dict(harness=self.harness), sample, reasons, now)
        self.assertEqual(wait, {"provider_wait": expected})
        self.assertIn("on-demand check", cli_views.provider_hint(wait))
        self.assertEqual(provider_wait.details(reasons, [], sample, "other"), dict(cause="login_changed"))
        for invalid in (now-1, True, now+61, "private"):
            self.assertEqual(provider_wait.public(expected | dict(refresh_after=invalid), now=now),
                             dict(cause="login_changed"))
        self.assertEqual(provider_wait.public(expected, now=now+15), dict(cause="login_changed"))
        self.assertEqual(provider_wait.public(expected | dict(cause="slots"), now=now), dict(cause="slots"))

    def test_last_exhausted_window_controls_the_reset(self):
        windows = [dict(status="exhausted", pct_remaining=0, resets_at=t) for t in (120, 160)]
        windows.append(dict(status="ok", pct_remaining=15, resets_at=180))
        summary = meter._quota_summary(windows, 100, 170, 110)
        self.assertEqual(summary["quota_resets_at"], 160)
        self.assertEqual(summary["quota_until"], 120)
        self.assertEqual(provider_wait.explain(["pool exhausted"], [summary], now=110)["reset_at"], 160)
