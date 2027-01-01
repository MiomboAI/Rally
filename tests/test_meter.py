"""A missing or ambiguous observation can never grant capacity."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.conformance_fixture import deployment
from tools.dispatcher import meter, orders, peer, placement, verify_local
from tools.dispatcher.collector import HARNESS, SOURCE
from tools.dispatcher.store import Store


class PoolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "quota"
        self.window = dict(status="ok", pct_remaining=50, resets_at=130)
        self.quota = dict(status="ok", windows=[self.window])
        self.authority = dict(auth_verified=True, model_verified=True, model="sample",
                              harness="fixture", slots=1)
        self.pool = self.quota | self.authority

    def read(self, at=100, **changes):
        self.path.write_text(json.dumps(dict(observed_at=at, pools={"pool-a": self.pool | changes})))
        return meter.read(self.path, "pool-a", 10, now=105)

    def test_binding_and_minimal_projection(self):
        self.assertEqual(self.read(private="discard"),
                         dict(id="pool-a", at=100, until=130, verified=True,
                              harness="fixture", model="sample", free=1))
        self.assertEqual(self.read(at="1970-01-01T00:01:40Z")["at"], 100)

    def test_rejects_stale_unknown_and_unverified(self):
        for change in (dict(at=94), dict(at=106), dict(at=True), dict(at=float("nan")),
                       dict(at="1970-01-01T00:01:40"), dict(auth_verified=1),
                       dict(model_verified=False), dict(slots=True), dict(model="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.read(**change)

    def test_login_state_only_pool_bounded_by_observation(self):
        # No quota readout and no credential expiry: admission rests on the
        # fresh observation and ends when that observation goes stale.
        result = self.read(windows=[])
        self.assertEqual(result["until"], 110)
        self.assertTrue(result["verified"])
        result = self.read(windows=[], credential_expires_at=108)
        self.assertEqual(result["until"], 108)
        with self.assertRaises(ValueError):
            self.read(windows=[], credential_expires_at=104)

    def test_sign_out_requires_a_fresh_explicit_negative_observation(self):
        negative = dict(auth_state="signed_out", auth_verified=False, model_verified=False,
                        status="unavailable", windows=[])
        with self.assertRaises(meter.PoolUnavailable) as caught:
            self.read(**negative)
        self.assertEqual(caught.exception.reason, meter.SIGNED_OUT)
        self.assertIsNone(caught.exception.model)
        for change in (dict(observed_at=90), dict(auth_verified=True), dict(auth_verified=0),
                       dict(auth_state="error"), dict(auth_state=None)):
            with self.subTest(change=change), self.assertRaises(ValueError) as failure:
                self.read(**(negative | change))
            self.assertNotIsInstance(failure.exception, meter.PoolUnavailable)
        with self.assertRaisesRegex(ValueError, "sign-in unverified"):
            self.read(auth_verified=False)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.read(auth_state="signed_out")

    def test_separate_runtime_sign_out_overrides_current_quota_and_stays_private(self):
        self.read()
        path = self.path.with_name("providers")
        row = dict(harness="fixture", auth_state="signed_out", auth_verified=False, detail="private")
        path.write_text(json.dumps(dict(observed_at=100, pools={"pool-a": row})))
        with self.assertRaises(meter.PoolUnavailable) as caught:
            meter.read(self.path, "pool-a", 10, 105, path)
        self.assertEqual(caught.exception.reason, meter.SIGNED_OUT)
        self.assertNotIn("private", str(caught.exception))
        path.write_text(json.dumps(dict(observed_at=90, pools={"pool-a": row})))
        with self.assertRaisesRegex(ValueError, "stale"):
            meter.read(self.path, "pool-a", 10, 105, path)

    def test_capped_exhausted_and_absent_pools_are_honestly_unavailable(self):
        for change in (dict(status="capped"), dict(status="exhausted"),
                       dict(windows=[dict(status="ok", pct_remaining=0, resets_at=130)]),
                       dict(windows=[dict(status="capped", pct_remaining=50, resets_at=130)])):
            with self.subTest(change=change), self.assertRaises(meter.PoolUnavailable) as caught:
                self.read(**change)
            self.assertEqual(caught.exception.harness, "fixture")
            self.assertEqual(caught.exception.model, "sample")
        self.path.write_text(json.dumps(dict(observed_at=100, pools={})))
        with self.assertRaises(meter.PoolUnavailable):
            meter.read(self.path, "pool-a", 10, now=105)
        # Invalid evidence is not unavailability.
        with self.assertRaises(ValueError) as caught:
            self.read(status="unknown")
        self.assertNotIsInstance(caught.exception, meter.PoolUnavailable)

    def test_unverified_exhaustion_blocks_without_publishing_an_allowance(self):
        row = dict(self.pool, windows=[dict(self.window, window_minutes=10080)], status="exhausted")
        for change in (dict(auth_verified=False), dict(model_verified=False)):
            self.path.write_text(json.dumps(dict(observed_at=100, pools={"pool-a": row | change})))
            with self.assertRaisesRegex(meter.PoolUnavailable, "exhausted") as caught:
                meter.read(self.path, "pool-a", 10, now=105, include_quota=True)
            self.assertEqual(caught.exception.quota, {})

    def test_all_windows_required(self):
        for change in (dict(pct_remaining=True), dict(pct_remaining=101),
                       dict(status="unknown"), dict(resets_at=105), dict(pct_remaining=float("inf"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.read(windows=[self.window, self.window | change])

    def test_separate_attestation_requires_independent_currency(self):
        self.pool = self.quota
        with self.assertRaises(ValueError):
            self.read()
        path = self.path.with_name("providers")
        for at in (94, 96):
            path.write_text(json.dumps(dict(observed_at=at, pools={"pool-a": self.authority})))
            if at < 95:
                with self.assertRaises(ValueError):
                    meter.read(self.path, "pool-a", 10, 105, path)
            else:
                self.assertEqual(meter.read(self.path, "pool-a", 10, 105, path)["at"], 96)

    def split(self, *, quota_at=100, login_at=134, quota=None, login=None):
        path = self.path.with_name("providers")
        quota_row = dict(account="same", status="ok", windows=[dict(self.window, resets_at=210)])
        authority = dict(self.authority, harness=HARNESS, account="same")
        for file, at, row in ((self.path, quota_at, quota_row | (quota or {})),
                              (path, login_at, authority | (login or {}))):
            file.write_text(json.dumps(dict(observed_at=at, pools={"pool-a": row})))
        return dict(pool_cache=str(self.path), provider_cache=str(path), provider_ttl=10,
                    node=dict(ttl=60, pools={HARNESS: "pool-a"}))

    def test_verified_quota_keeps_its_own_age_and_expires_with_either_input(self):
        config = self.split()
        self.assertEqual(list(verify_local._meters(config, 135)), [dict(harness=HARNESS, state="measured")])
        result = meter.configured(config, "pool-a", 60, 135, include_quota=True)
        self.assertEqual((result["at"], result["quota_at"], result["quota_until"], result["until"]),
                         (100, 100, 144, 144))
        config = self.split(quota_at=80, login_at=133)
        result = meter.configured(config, "pool-a", 60, 135, include_quota=True)
        self.assertEqual((result["quota_until"], result["until"]), (140, 140))
        config = self.split(quota_at=134, login_at=131)
        result = meter.configured(config, "pool-a", 60, 135, include_quota=True)
        self.assertEqual((result["at"], result["quota_at"], result["until"]), (131, 134, 141))

    def test_split_sources_fail_closed_at_each_deadline_and_with_future_rows(self):
        for args in (dict(login_at=125), dict(quota_at=75), dict(login_at=136), dict(quota_at=136),
                     dict(login=dict(observed_at=120)), dict(quota=dict(observed_at=65)),
                     dict(login=dict(observed_at=136)), dict(quota=dict(observed_at=136))):
            config = self.split(**args)
            with self.subTest(args=args):
                with self.assertRaisesRegex(ValueError, "observation stale"):
                    meter.configured(config, "pool-a", 60, 135)
                self.assertEqual(list(verify_local._meters(config, 135))[0]["state"], "stale")

    def test_fresh_sign_in_does_not_reset_weekly_quota_or_hide_exhaustion(self):
        quota = dict(status="exhausted", windows=[dict(status="exhausted", pct_remaining=0,
                                                       resets_at=210, window_minutes=10080)])
        for timestamp in (132, 134):
            config = self.split(login_at=timestamp, quota=quota)
            with self.assertRaises(meter.PoolUnavailable) as denied:
                meter.configured(config, "pool-a", 60, 135, include_quota=True)
            reading = denied.exception.quota
            self.assertEqual((reading["quota_at"], reading["weekly_pct"], reading["weekly_resets_at"],
                              reading["quota_until"]), (100, 0, 210, timestamp + 10))
            self.assertEqual(list(verify_local._meters(config, 135)), [dict(harness=HARNESS, state="exhausted")])
        config = self.split(quota=quota, login=dict(account="changed"))
        with self.assertRaises(meter.SuspectMeter):
            meter.configured(config, "pool-a", 60, 135)
        self.assertEqual(list(verify_local._meters(config, 135))[0]["state"], "unverified")

    def test_split_caches_obey_credential_expiry_even_with_future_quota_reset(self):
        config = self.split(login=dict(credential_expires_at=138))
        result = meter.configured(config, "pool-a", 60, 135, include_quota=True)
        self.assertEqual(result["until"], 138)
        self.assertEqual(result["quota_until"], 138)
        with self.assertRaisesRegex(ValueError, "credential expired"):
            meter.configured(config, "pool-a", 60, 138)

    def test_split_cache_limits_are_finite_and_never_relax_the_worker_limit(self):
        config = self.split(login_at=130, quota_at=130)
        for bad in (False, 0, -1, "300", None, float("inf"), float("nan")):
            with self.subTest(age=bad), self.assertRaises(ValueError):
                meter.configured(dict(config, provider_ttl=bad), "pool-a", 60, 135)
        result = meter.configured(dict(config, provider_ttl=120), "pool-a", 60, 135)
        self.assertEqual(result["until"], 190)
        config = self.split(login=dict(observed_at=128), quota=dict(windows=[]))
        self.assertEqual(meter.configured(config, "pool-a", 60, 135)["until"], 138)
        config = self.split(login=dict(auth_state="signed_out", auth_verified=False))
        with self.assertRaises(meter.PoolUnavailable) as caught:
            meter.configured(config, "pool-a", 60, 135)
        self.assertEqual(caught.exception.until, 144)

    def test_rewriting_either_file_does_not_retimestamp_its_pools(self):
        config = self.split(quota_at=135, login_at=135, quota=dict(observed_at=90),
                            login=dict(observed_at=132))
        reading = meter.configured(config, "pool-a", 60, 135, include_quota=True)
        self.assertEqual((reading["at"], reading["quota_at"], reading["until"]), (90, 90, 142))
        config = self.split(quota_at=135, login_at=135, quota=dict(observed_at=77))
        self.assertEqual(meter.configured(config, "pool-a", 60, 135)["until"], 137)

    def test_cloned_windows_or_account_block_every_affected_pool(self):
        for alias in (self.pool | {"windows": [self.window | {"resets_at": "1970-01-01T00:02:10Z"}]},
                      self.pool | {"account_id": "EXAMPLE", "windows": [self.window | {"pct_remaining": 73}]}):
            pools = {"pool-a": dict(self.pool, account={"id": "example"}),
                     "pool-b": alias, "pool-c": alias,
                     "pool-d": dict(self.pool, windows=[dict(self.window, pct_remaining=1)])}
            self.path.write_text(json.dumps(dict(observed_at=100, pools=pools)))
            for key in ("pool-a", "pool-b", "pool-c"):
                with self.assertRaisesRegex(meter.SuspectMeter, "suspect meter"):
                    meter.read(self.path, key, 10, 105)
            self.assertTrue(meter.read(self.path, "pool-d", 10, 105)["verified"])

    def test_stale_pool_inside_fresh_cache(self):
        with self.assertRaises(ValueError):
            self.read(observed_at=1)


class DedicatedPoolTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "observation"
        self.config = dict(dedicated_pool="pool-a", pool_cache=str(self.path))
        self.window = dict(status="ok", pct_remaining=25, resets_at=140)
        self.row = dict(status="ok", harness=HARNESS, auth_verified=True, model_verified=True,
                        model="sample", auth_state="signed_in", windows=[self.window])

    def write(self, row=None, **changes):
        data = dict(source=SOURCE, observed_at=100, pools={"pool-a": self.row if row is None else row})
        self.path.write_text(json.dumps(data | changes))

    def read(self, **config):
        return meter.configured(self.config | config, "pool-a", 10, now=105)

    def test_only_explicit_dedication_enables_a_local_limit(self):
        self.write(dict(self.row, private="discard"))
        self.assertEqual(self.read(), dict(id="pool-a", at=100, until=140, verified=True, free=1,
                                           harness=HARNESS, model="sample", provider_slots=None, local_limit=1))
        for config in ({}, dict(dedicated_pool=""), dict(dedicated_pool="pool-b")):
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "missing measured"):
                meter.configured(dict(pool_cache=str(self.path), **config), "pool-a", 10, now=105)
        self.write(dict(self.row, slots=4))
        self.assertEqual(self.read(dedicated_pool="pool-b")["free"], 4)
        with self.assertRaisesRegex(ValueError, "slots"):
            self.read()

    def test_reject_split_authority_shares_wrong_collector_or_extra_pool(self):
        self.write()
        for config in (dict(shares={"pool-a": {"node-a": 1}}), dict(shares={"pool-b": {"node-a": 1}}),
                       dict(provider_cache=str(self.path))):
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "shares or provider_cache"):
                self.read(**config)
        with self.assertRaisesRegex(ValueError, "single observation"):
            meter.read(self.path, "pool-a", 10, 105, self.path, dedicated=True)
        for changes in (dict(source=None), dict(source="other"), dict(pools={"pool-b": self.row}),
                        dict(pools={"pool-a": self.row, "pool-b": self.row})):
            self.write(**changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "configured dedicated pool"):
                self.read()

    def test_requires_fresh_verified_login_model_and_every_quota_window(self):
        for changes in (dict(harness="other"), dict(slots=None), dict(slots=1),
                        dict(observed_at=90), dict(observed_at=106), dict(auth_verified=1),
                        dict(auth_state="unknown"), dict(auth_verified=False), dict(model_verified=False),
                        dict(model=""), dict(windows=[]), dict(windows=None),
                        dict(windows=[self.window, dict(self.window, resets_at=105)]),
                        dict(windows=[dict(self.window, pct_remaining=101)])):
            self.write(self.row | changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError) as failure:
                self.read()
            self.assertNotIsInstance(failure.exception, meter.PoolUnavailable)
        self.write(observed_at=90)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.read()
        for changes in (dict(status="exhausted", windows=[]), dict(windows=[dict(self.window, pct_remaining=0)])):
            self.write(self.row | changes)
            with self.assertRaisesRegex(meter.PoolUnavailable, "pool exhausted"):
                self.read()

    def test_unavailable_is_distinct_from_fresh_sign_out_and_never_forwards_details(self):
        failed = dict(status="unavailable", harness=HARNESS, auth_verified=False,
                      model_verified=False, windows=[], detail="private")
        config = self.config | dict(node=dict(pool="pool-a", ttl=10))
        for row, reason in ((failed, meter.COLLECTOR_UNAVAILABLE),
                            (dict(failed, auth_state="signed_out"), meter.SIGNED_OUT)):
            self.write(row)
            with self.assertRaises(ValueError) as failure:
                self.read()
            self.assertEqual(str(failure.exception), reason)
            self.assertEqual(isinstance(failure.exception, meter.PoolUnavailable), reason == meter.SIGNED_OUT)
            with self.assertRaises(ValueError) as unresolved:
                orders.resolve(dict(harness=HARNESS), config, 105)
            self.assertIn(reason, str(unresolved.exception))
            self.assertNotIn("private", str(unresolved.exception))
            self.write(row, observed_at=90)
            with self.assertRaisesRegex(ValueError, "stale"):
                self.read()

    def test_receiver_admits_one_at_a_time_and_advertises_no_provider_slot_count(self):
        config, probes = deployment(self.root)
        node = config["nodes"]["node-a"]
        routes_config = dict(config | self.config, node=node)
        now = time.time()
        self.write(dict(self.row, windows=[dict(self.window, resets_at=now + 120)]), observed_at=now)
        with patch.object(peer.platform, "node", return_value="node-a"), \
                patch.object(peer.platform, "system", return_value="Linux"), \
                patch.object(peer.LocalRoutes, "recorded", return_value=True), \
                patch.object(peer.LocalRoutes, "request", return_value=probes["node-a"]):
            routes = peer.LocalRoutes(routes_config, self.root, "node-a")
            sample = routes.sample("node-a")
        store = Store(self.root / "store")
        self.addCleanup(store.db.close)
        samples = {"node-a": sample}

        def capacity():
            row, = peer.snapshot(store, "node-a", dict(samples=samples), node)["pools"]
            self.assertIsNone(row["provider_slots"])
            self.assertEqual(row["local_limit"], 1)
            return row

        self.assertEqual(capacity()["free"], 1)
        job = config["jobs"]["sample"]
        first = store.submit(job)
        second = store.submit(dict(job, targets={"node-a": "other"}))
        self.assertIsNotNone(store.reserve(first, routes.nodes, samples))
        self.assertIsNone(store.reserve(second, routes.nodes, samples))
        full = capacity()
        self.assertEqual(full["free"], 0)
        self.assertIn("dedicated local limit", full["blocker"])
        self.assertIn(full["blocker"], str(store.get(second)["why"]))
        self.assertTrue(placement.availability(full["blocker"]))
