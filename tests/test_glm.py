"""Inert Pi and HTTPS fixtures, private caches and direct peer placement."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tests import test_queue_management
from tools.dispatcher import (collector, dashboard_resources, glm, glm_probe, meter, orders,
                              placement, preflight, refresh, resources, verify_local)


def reply(now, short=30, week=40):
    return dict(code=200, success=True, data=dict(limits=[
        dict(type="TOKENS_LIMIT", unit=3, number=5, percentage=short, nextResetTime=int((now+300)*1000)),
        dict(type="TIME_LIMIT", unit=5, number=1, percentage=100),
        dict(type="TOKENS_LIMIT", unit=6, number=1, percentage=week, nextResetTime=int((now+900)*1000))]))


def observation(short=30, week=40):
    now = time.time()
    return dict(harness="pi", model=glm.MODEL, provider=glm.PROVIDER, auth_verified=True, model_verified=True,
                login_stamp=[1, 2], auth_state="signed_in", status="exhausted" if 100 in (short, week) else "ok",
                windows=glm_probe.windows(reply(now, short, week), now))


class Probe(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(glm_probe, "login_stamp", return_value=[1, 2]))
        self.pi = self.enterContext(patch.object(subprocess, "run"))
        self.https = self.enterContext(patch.object(glm_probe.http.client, "HTTPSConnection"))
        self.response = self.https.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = json.dumps(reply(time.time())).encode()
        self.reset()

    def reset(self, *, before="private", after="private", provider=glm.PROVIDER, model=glm.MODEL):
        def auth(key):
            data = dict(status="ready", credentials=key, provider=provider, authType="api_key")
            return subprocess.CompletedProcess([], 0, json.dumps(data).encode())

        catalog = subprocess.CompletedProcess([], 0, f"{glm.PROVIDER} {model} sample".encode())
        self.pi.side_effect = [auth(before), catalog, auth(after)]

    def test_private_credential_exact_model_read_only_and_token_windows_only(self):
        row = glm_probe.probe(Path.cwd())
        self.assertNotIn("private", json.dumps(row))
        self.assertEqual([(w["window_minutes"], w["pct_remaining"]) for w in row["windows"]],
                         [(300, 70), (10080, 60)])
        self.assertEqual(row["status"], "ok")
        self.https.assert_called_once_with("open.bigmodel.cn", timeout=6)
        request = self.https.return_value.request.call_args
        self.assertEqual(request.args, ("GET", "/api/monitor/usage/quota/limit"))
        self.assertEqual(request.kwargs["headers"]["Authorization"], "private")
        self.https.return_value.close.assert_called_once()
        checks = self.pi.call_args_list
        self.assertEqual(len(checks), 3)
        self.assertIn("--no-refresh", checks[0].args[0])
        self.assertEqual(checks[0], checks[-1])
        self.assertIn("--no-extensions", checks[1].args[0])
        self.assertNotIn("private", str(checks))
        self.assertTrue(all(c.kwargs["stderr"] == subprocess.DEVNULL for c in checks))

    def test_missing_model_wrong_login_and_invalid_header_never_contact_provider(self):
        for kwargs in (dict(provider="other"), dict(model=glm.MODEL+"0"), dict(before="x\r\ny"),
                       dict(before=""), dict(before="two words")):
            self.reset(**kwargs)
            with self.assertRaises(glm_probe.Unavailable):
                glm_probe.probe(Path.cwd())
        self.https.assert_not_called()

    def test_changed_login_redirects_errors_and_oversize_fail_closed(self):
        self.reset(after="other")
        with self.assertRaisesRegex(glm_probe.Unavailable, "login_changed"):
            glm_probe.probe(Path.cwd())
        for code, issue in ((301, "quota"), (401, "auth"), (403, "auth"), (429, "quota"),
                            (500, "quota"), (200, "quota")):
            self.reset()
            self.response.status = code
            self.response.read.return_value = b"x" * (glm_probe.MAX_BYTES + 1)
            with self.assertRaisesRegex(glm_probe.Unavailable, issue):
                glm_probe.probe(Path.cwd())
        self.assertEqual(self.https.return_value.request.call_count, 7)
        self.assertEqual(self.https.return_value.close.call_count, 7)

    def test_only_an_unused_window_can_omit_a_reset_time(self):
        now = time.time()
        payload = reply(now, short=0)
        short = payload["data"]["limits"][0]
        del short["nextResetTime"]
        self.assertEqual(glm_probe.windows(payload, now)[0],
                         dict(status="ok", pct_remaining=100, idle=True, window_minutes=300))
        for change in (dict(percentage=1), dict(percentage=100), dict(nextResetTime=None),
                       dict(nextResetTime=False), dict(nextResetTime=0)):
            with self.subTest(change=change), self.assertRaises(glm_probe.Unavailable):
                modified = reply(now)
                modified["data"]["limits"][0] = short | change
                glm_probe.windows(modified, now)

    def test_require_complete_consistent_nonexpired_windows(self):
        now = time.time()
        data = reply(now)
        first, tools, week = data["data"]["limits"]
        invalid = [[], [first, tools], [first, week, first], [week, week], [tools]]
        invalid += [[first | change, week] for change in (
            dict(type="TIME_LIMIT"), dict(unit=4), dict(number=True), dict(number=1),
            dict(percentage=None), dict(percentage=True), dict(percentage=-1), dict(percentage=101),
            dict(percentage=float("nan")), dict(percentage=float("inf")), dict(nextResetTime=int(now*1000)))]
        for limits in invalid:
            with self.assertRaises(glm_probe.Unavailable):
                glm_probe.windows(dict(data, data=dict(limits=limits)), now)
        for change in (dict(success=False), dict(code=500)):
            with self.assertRaises(glm_probe.Unavailable):
                glm_probe.windows(data | change, now)


class GLMWorker(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("platform.system", return_value="Linux"))
        self.stamp = self.enterContext(patch.object(glm_probe, "login_stamp", return_value=[1, 2]))
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.directory / "worker.json"
        self.cache = glm.location(self.path)
        node = dict(os="Linux", ttl=300, slots=8, pools={"pi": "pool-b", collector.HARNESS: "pool-a"})
        self.cfg = dict(node=node, glm_pool="pool-b", glm_cache=str(self.cache), glm_slots=1,
                        provider_ttl=300, members={"node-a": "test"}, workers=["node-a"],
                        pool_cache=str(self.directory / "external"))
        self.save()
        self.wake = threading.Event()
        self.refresh = glm.DemandRefresh(self.cfg, self.path, self.wake)
        self.probe = self.enterContext(patch.object(glm_probe, "probe", return_value=observation()))

    def save(self, **changes):
        self.path.write_text(json.dumps(self.cfg | changes))
        self.path.chmod(0o600)

    def read(self, now=None):
        return meter.configured(self.cfg, "pool-b", 300, now, include_quota=True)

    def write(self, row, **extra):
        cache = dict(source=glm.SOURCE, observed_at=time.time(), pools={"pool-b": row})
        self.cache.write_text(json.dumps(cache | extra) + "\n")
        self.cache.chmod(0o600)

    def test_distinct_private_cache_no_shared_slots_and_no_legacy_bypass(self):
        old = dict(harness="pi", provider=glm.PROVIDER, model="older", model_verified=True,
                   auth_verified=True, windows=[], status="ok", slots=64)
        Path(self.cfg["pool_cache"]).write_text(json.dumps(dict(observed_at=time.time(),
            pools={"pool-b": old, "pool-c": old}, best_models={"pi": "older"})))
        with self.assertRaises(meter.PoolUnavailable):
            self.read()
        with self.assertRaisesRegex(ValueError, "conflicts"):
            meter.configured(self.cfg, "pool-c", 300)
        with self.assertRaisesRegex(ValueError, "not verified"):
            orders.resolve(dict(harness="pi"), self.cfg, time.time())
        self.assertTrue(self.refresh.collect())
        row = self.read()
        self.assertEqual((row["free"], row["local_limit"], row["provider_slots"]), (1, 1, None))
        self.assertEqual((row["weekly_pct"], row["quota_pct"], row["until"] - row["at"]), (60, 60, 90))
        self.assertEqual(row["quota_until"], row["until"])
        self.assertIn("1/1 local Pi", placement.pool_blocker(row, 1))
        self.assertNotIn("login_stamp", json.dumps(row))
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o600)
        job = orders.resolve(dict(harness="pi", authorization="fixture"), self.cfg, time.time())
        self.assertEqual((job["model"], job["provider"], job["effort"]), (glm.MODEL, glm.PROVIDER, "max"))
        self.assertTrue(self.refresh.collect())
        self.probe.assert_called_once()

    def test_exhausted_window_attests_model_and_reset_but_never_authorizes(self):
        for short, week in ((100, 12), (2, 100), (100, 100)):
            self.write(observation(short, week))
            with self.assertRaises(meter.PoolUnavailable) as caught:
                self.read()
            result = caught.exception
            self.assertEqual(result.reason, "pool exhausted")
            self.assertEqual(result.local_limit, 1)
            self.assertEqual(result.quota["five_hour_pct"], 100 - short)
            self.assertEqual((result.provider, result.model), (glm.PROVIDER, glm.MODEL))
            self.assertEqual((result.quota["quota_pct"], result.quota["weekly_pct"]), (0, 100 - week))
            self.assertEqual(next(verify_local._meters(self.cfg, time.time()))["state"], "exhausted")
            self.assertEqual(orders.provider_evidence(self.cfg, time.time())["best_models"]["pi"], glm.MODEL)
            with self.assertRaisesRegex(meter.PoolUnavailable, "stale"):
                self.read(result.quota["quota_until"])

    def test_new_window_is_usable_only_for_the_observation_lifetime(self):
        now = time.time()
        row = observation(0, 86)
        data = reply(now, short=0, week=86)
        del data["data"]["limits"][0]["nextResetTime"]
        row["windows"] = glm_probe.windows(data, now)
        self.write(row)
        verified = self.read()
        self.assertEqual(verified["quota_pct"], 14)
        self.assertEqual(verified["five_hour_pct"], 100)
        self.assertTrue(dashboard_resources.quota(verified)["five_hour_idle"])
        self.assertNotIn("five_hour_resets_at", resources.public_quota(verified))
        self.assertEqual(verified["quota_resets_at"], verified["weekly_resets_at"])
        self.assertEqual(verified["until"], verified["at"]+90)
        with self.assertRaisesRegex(meter.PoolUnavailable, "stale"):
            self.read(verified["until"])
        row["windows"][0]["pct_remaining"] = 99
        self.write(row)
        with self.assertRaises(meter.PoolUnavailable):
            self.read()

    def test_idle_windows_never_fabricate_resets_or_extend_stale_quota(self):
        now = time.time()
        data = reply(now, short=0, week=0)
        for limit in data["data"]["limits"]:
            limit.pop("nextResetTime", None)
        row = observation(0, 0) | dict(windows=glm_probe.windows(data, now))
        self.write(row)
        result = self.read()
        visible = resources.public_quota(result)
        self.assertEqual(visible, dashboard_resources.quota(result))
        self.assertEqual((visible["quota_pct"], visible["weekly_pct"]), (100, 100))
        self.assertNotIn("quota_resets_at", visible)
        self.assertNotIn("weekly_resets_at", visible)
        for change in (dict(quota_pct=0), dict(quota_idle=1), dict(quota_resets_at=None),
                       dict(quota_until=visible["quota_at"]+100)):
            self.assertNotIn("quota_pct", resources.public_quota(visible | change))
        self.assertNotIn("weekly_pct", resources.public_quota(visible, now=result["until"]))

    def test_reset_and_login_replacement_invalidate_even_a_recent_reading(self):
        row = observation()
        row["windows"][0]["resets_at"] = time.time()+3
        self.write(row)
        reading = self.read()
        self.assertEqual(reading["until"], row["windows"][0]["resets_at"])
        with self.assertRaisesRegex(meter.PoolUnavailable, "stale"):
            self.read(reading["until"])
        self.stamp.return_value = [1, 3]
        with self.assertRaisesRegex(meter.PoolUnavailable, "changed"):
            self.read()
        self.stamp.return_value = [1, 2]
        for change in (dict(slots=42), dict(auth_verified=False), dict(model_verified=False),
                       dict(status="exhausted"), dict(model="other"), dict(provider="other"), dict(windows=[])):
            self.write(row | change)
            with self.assertRaises(meter.PoolUnavailable):
                self.read()
        self.write(row, observed_at=time.time()+60)
        with self.assertRaisesRegex(meter.PoolUnavailable, "stale"):
            self.read()

    def test_receiver_rechecks_policy_under_an_independent_nonblocking_lock(self):
        for change in (dict(glm_slots=2), dict(glm_pool="other"), dict(workers=[])):
            self.save(**change)
            self.assertFalse(self.refresh.collect())
        self.save()
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.refresh.collect()
        self.save()
        self.cache.symlink_to(self.path)
        with self.assertRaises(OSError):
            self.refresh.collect()
        self.cache.unlink()
        self.write(observation(), source="foreign")
        self.assertFalse(self.refresh.collect())
        self.assertEqual(json.loads(self.cache.read_bytes())["source"], "foreign")
        self.cache.unlink()
        with refresh.locked(self.directory, roster=self.path.name):
            with self.assertRaisesRegex(ValueError, "Another collector"):
                self.refresh.collect()
        self.probe.assert_not_called()
        with refresh.locked(self.directory):
            self.assertTrue(self.refresh.collect())

    def test_two_builtin_meters_use_separate_files_and_preserve_one_another(self):
        login = collector.location(self.path, active=True)
        self.cfg.update(login_cache=str(login), login_pool="pool-a", recover_login=True)
        self.save()
        first = observation()
        first.update(harness=collector.HARNESS, model="sample")
        for field in ("provider", "login_stamp"):
            first.pop(field)
        with patch.object(collector, "probe", return_value=first):
            self.assertEqual(collector.run(self.cfg, self.path, watch=False, recovery=True), 0)
        saved = login.read_bytes()
        self.assertTrue(self.refresh.collect())
        self.assertEqual(login.read_bytes(), saved)
        models = orders.provider_evidence(self.cfg, time.time())["pools"]
        self.assertEqual((models["pool-a"]["model"], models["pool-b"]["model"]), ("sample", glm.MODEL))
        self.cache.write_text("{}\n")
        self.assertEqual(orders.resolve(dict(harness=collector.HARNESS, authorization="fixture"),
                                        self.cfg, time.time())["model"], "sample")
        with self.assertRaises(meter.PoolUnavailable):
            self.read()

    def test_immediate_login_swap_forces_new_observation_without_a_cooldown(self):
        self.assertTrue(self.refresh.collect())
        self.stamp.return_value = [3, 4]
        self.probe.return_value = observation(100) | {"login_stamp": [3, 4]}
        report = dict(samples={"node-a": dict(pools={})})
        refreshed = self.refresh.snapshot(report, "node-a")["samples"]["node-a"]
        self.assertEqual(refreshed["unavailable_pools"][0]["reason"], "pool exhausted")
        self.assertEqual(self.probe.call_count, 2)

    def test_runtime_skill_pins_are_independent_of_saved_provider_policy(self):
        self.cfg["node"]["sync"] = {"pi": {"skills": []}}
        self.assertTrue(self.refresh.collect())
        self.save(node=self.cfg["node"] | {"slots": 7})
        self.assertFalse(self.refresh.collect())
        self.probe.assert_called_once()

    def test_policy_change_while_checking_cannot_publish(self):
        self.probe.side_effect = lambda _: self.save(glm_slots=2) or observation()
        self.assertFalse(self.refresh.collect())
        self.assertFalse(self.cache.exists())
        for change in (dict(glm_slots=0), dict(glm_slots=9), dict(glm_slots=True), dict(provider_ttl=False),
                       dict(glm_pool="pool-a"), dict(glm_cache=str(self.path)), dict(shares={"pool-b": {}})):
            with self.assertRaises(ValueError):
                glm.policy(self.cfg | change, 90)

    def test_rejected_or_failed_quota_revokes_old_capacity_and_backs_off(self):
        self.write(observation(), observed_at=time.time()-55)
        self.probe.side_effect = OSError("private response")
        self.refresh.poll()
        self.assertTrue(self.wake.wait(2))
        report = dict(samples={"node-a": dict(pools={"pool-b": dict(free=64)})})
        for _ in range(3):
            sample = self.refresh.snapshot(report, "node-a")["samples"]["node-a"]
            self.assertFalse(sample["pools"])
            self.assertGreater(sample["provider_refresh_after"]["pi"], time.time())
            self.assertIn("quota check unavailable", sample["unavailable_pools"][0]["reason"])
        self.assertNotIn("private", self.cache.read_text()+json.dumps(sample))
        self.probe.assert_called_once()

    def test_one_shared_check_during_burst_keeps_sibling_and_original_probe_time(self):
        start, finish = threading.Event(), threading.Event()
        sibling = dict(id="pool-a", free=3)
        sample = dict(pools={"pool-a": sibling}, at=time.time()-20,
                      provider_refresh_after={collector.HARNESS: time.time()+35})
        original = dict(samples={"node-a": sample})

        def slow(_):
            start.set()
            finish.wait(4)
            return observation()

        self.probe.side_effect = slow
        with ThreadPoolExecutor(8) as pool:
            requests = [pool.submit(self.refresh.snapshot, original, "node-a", timeout=4) for _ in range(8)]
            self.assertTrue(start.wait(2))
            self.refresh.poll()
            pending = self.refresh.snapshot(original, "node-a", timeout=0)["samples"]["node-a"]
            self.assertIn("refresh pending", pending["unavailable_pools"][0]["reason"])
            finish.set()
            for request in requests:
                current = request.result()["samples"]["node-a"]
                self.assertEqual(current["provider_refresh_after"], sample["provider_refresh_after"])
                self.assertEqual(current["at"], sample["at"])
                self.assertEqual(current["pools"]["pool-a"], sibling)
                self.assertEqual(current["pools"]["pool-b"]["free"], 1)
        self.probe.assert_called_once()
        self.assertNotIn("pool-b", sample["pools"])


class DirectPeer(unittest.TestCase):
    send = test_queue_management.QueueManagement.send
    query = test_queue_management.QueueManagement.query
    sample_at = test_queue_management.QueueManagement.sample_at
    store = test_queue_management.QueueManagement.store

    def setUp(self):
        test_queue_management.QueueManagement.setUp(self)
        self.enterContext(patch("platform.system", return_value="Linux"))
        self.enterContext(patch.object(glm_probe, "login_stamp", return_value=[1, 2]))
        self.probe = self.enterContext(patch.object(glm_probe, "probe", return_value=observation()))
        worker = self.workers["node-a"]
        path = self.root / "worker.json"
        node = worker.config["node"]
        node["pools"] = {self.harness: "pool-a", "pi": "pool-b"}
        node["capabilities"]["pi"] = "pi"
        node["sync"]["pi"] = node["sync"][self.harness]
        for key in ("harness_versions", "harness_latest", "capabilities", "sync"):
            self.sample_at("node-a")[key]["pi"] = self.sample_at("node-a")[key][self.harness]
        worker.config.update(glm_pool="pool-b", glm_cache=str(glm.location(path)), glm_slots=1)
        worker.intake_config.update(worker.config)
        path.write_text(json.dumps(worker.config))
        path.chmod(0o600)
        worker.glm_refresh = glm.DemandRefresh(worker.config, path, worker.wake)
        self.pi = dict(self.body, harness="pi", model=glm.MODEL, provider=glm.PROVIDER, effort="max")
        self.pi.pop("fast")
        self.pi.pop("persistent")

    def test_preflight_and_direct_submission_use_current_observation_without_launch(self):
        self.assertTrue(self.send(dict(self.body, action="preflight"))["ready"])
        self.probe.assert_not_called()
        preview = self.send(dict(self.pi, action="preflight"))
        self.assertTrue(preview["ready"], preview)
        self.assertFalse(self.store("node-a").queue())
        self.assertFalse(list(self.home.iterdir()))
        accepted = self.send(self.pi)
        self.assertIn("id", accepted)
        self.assertEqual(accepted["model"], glm.MODEL)
        self.assertEqual(len(self.store("node-a").queue()), 1)
        self.probe.assert_called_once()

    def test_failed_check_blocks_only_this_model_and_redacts_provider_errors(self):
        self.probe.side_effect = glm_probe.Unavailable("auth")
        preview = self.send(dict(self.pi, action="preflight"))
        self.assertFalse(preview["ready"])
        worker = preview["workers"]["node-a"]
        self.assertIn("denied quota access", str(worker["reasons"]))
        self.assertEqual(worker["provider_wait"]["cause"], "unverified")
        self.assertTrue(self.send(dict(self.body, action="preflight"))["ready"])
        self.probe.assert_called_once()

    def test_direct_submit_can_recover_a_missing_reading_and_explain_quota(self):
        self.probe.return_value = observation(100)
        result = self.send(self.pi)
        self.assertEqual(result["provider_wait"]["cause"], "quota")
        preview = self.send(dict(self.pi, action="preflight"))
        self.assertFalse(preview["ready"])
        self.assertEqual(preview["workers"]["node-a"]["provider_wait"], result["provider_wait"])
        self.assertNotIn("login_stamp", json.dumps([result, preview]))
        self.probe.assert_called_once()

    def test_matching_exhaustion_outweighs_an_unknown_sibling_on_direct_intake(self):
        sample = self.sample_at("node-a")
        sample["unavailable_pools"] = [dict(id="pool-c", declared_for="pi-other",
                                             reason="pool absent from meter evidence (capped or removed)")]
        worker = self.workers["node-a"]
        worker.config["node"]["pools"]["pi-other"] = "pool-c"
        worker.glm_refresh.path.write_text(json.dumps(worker.config))
        self.probe.return_value = observation(10, 100)
        result = self.send(self.pi)
        self.assertEqual(result["provider_wait"]["cause"], "weekly_quota")
        reading = worker.glm_refresh.snapshot(worker.report, "node-a")
        from tools.dispatcher import peer
        report = peer.snapshot(self.store("node-a"), "node-a", reading, worker.config["node"])
        pool, = [p for p in report["pools"] if p["harness"] == "pi"]
        self.assertEqual((pool["free"], pool["local_limit"], pool["provider_slots"]), (0, 1, None))
        self.assertEqual((pool["five_hour_pct"], pool["weekly_pct"]), (90, 0))

    def test_placement_hints_skip_unrelated_work_and_never_send_task_text(self):
        def hint(order):
            return preflight.hint(self.key, "", order)["body"]

        body = hint(self.pi)
        self.assertTrue(body["check_glm"])
        self.assertFalse(body["check_login"])
        self.assertNotIn(self.pi["task"], json.dumps(body))
        self.assertTrue(hint(dict(model=glm.MODEL))["check_glm"])
        self.assertNotIn("check_glm", hint({}))
        for other in (self.body, dict(self.pi, provider="another"), dict(self.pi, model="another")):
            self.assertNotIn("check_glm", hint(other))
