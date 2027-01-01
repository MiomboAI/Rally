"""Browser API and peer observations using only local fixtures."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import ipaddress
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tools.dispatcher import dashboard, dashboard_resources


class DashboardHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshots = dashboard.Snapshots(config=None, interval=10, wait=2)
        server = dashboard.server(0, cls.snapshots)
        cls.addClassCleanup(server.server_close)
        cls.address = server.server_address
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 2)
        cls.addClassCleanup(server.shutdown)

    def request(self, path, *, method="GET", marker=None, **headers):
        if marker is not None:
            headers["X-Rally-Dashboard"] = marker
        connection = HTTPConnection(*self.address, timeout=5)
        try:
            connection.request(method, path, headers=headers)
            reply = connection.getresponse()
            body = reply.read()
            self.assertIsNone(reply.getheader("Access-Control-Allow-Origin"))
            return reply.status, reply.headers, body
        finally:
            connection.close()

    def test_loopback_serves_only_dashboard_assets(self):
        self.assertTrue(ipaddress.ip_address(self.address[0]).is_loopback)
        for path, content in (("/", "html"), ("/app.js", "javascript"), ("/styles.css", "css"),
                              ("/resources.js", "javascript"), ("/resources.css", "css"),
                              ("/terminal.js", "javascript"), ("/terminal.css", "css"),
                              ("/ghostty-web.js", "javascript"), ("/ghostty-vt.wasm", "wasm"),
                              ("/rally.svg", "svg"), ("/rally-wordmark-dark.svg", "svg")):
            with self.subTest(path=path):
                code, headers, body = self.request(path)
                self.assertEqual(code, 200)
                self.assertIn(content, headers.get_content_type())
                self.assertTrue(body.strip())
                if path.endswith(".wasm"):
                    self.assertTrue(body.startswith(b"\0asm"))
                    self.assertEqual(headers["Content-Type"], "application/wasm")
                if path == "/":
                    csp = headers["Content-Security-Policy"]
                    self.assertIn("'wasm-unsafe-eval'", csp)
                    self.assertNotIn("'unsafe-eval'", csp)
        for path in ("/api/status", "/api/submit", "/config.json", "/README.md"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, marker="1")[0], 404)

    def test_demo_views_are_explicit_and_include_sample_work(self):
        for path in ("/api/active", "/api/all"):
            with self.subTest(path=path):
                code, headers, body = self.request(path, marker="1")
                self.assertEqual(code, 200)
                self.assertEqual(headers.get_content_type(), "application/json")
                self.assertIn("no-store", headers["Cache-Control"])
                data = json.loads(body)
                self.assertIs(data["demo"], True)
                self.assertEqual(data["interval"], 10)
                self.assertGreater(data["at"], 0)
                self.assertTrue(data["machines"])
                self.assertTrue(data["tasks"])
                self.assertIsInstance(data["unavailable"], dict)
                finished = any(t["state"] == "succeeded" for t in data["tasks"])
                self.assertEqual(finished, path == "/api/all")

    def test_demo_has_both_slot_sources_placement_reasons_and_current_traces(self):
        sample = json.loads(self.request("/api/active", marker="1")[2])
        workers = [m for m in sample["machines"].values() if m["role"] == "worker"]
        pools = [p for m in workers for p in m["pools"]]
        self.assertTrue(any("provider_slots" in p for p in pools))
        self.assertTrue(any("local_limit" in p and "provider_slots" not in p for p in pools))
        self.assertTrue(any(p["quota_pct"] == 0 and p["blocker"] for p in pools))
        self.assertTrue(any(p["quota_pct"] == 0 and p["weekly_pct"] > 0 for p in pools))
        self.assertTrue(any(p.get("registration_warning") and not p.get("blocker") for p in pools))
        for worker in workers:
            recent = worker["resource_history"]
            self.assertGreater(len(recent), 1)
            self.assertEqual(recent[-1], {key: worker[key] for key in ("at", *dashboard_resources.HISTORY)})
        waiting = [t for t in sample["tasks"] if t["state"] == "queued"]
        self.assertGreater(len(waiting), 1)
        for task in waiting:
            self.assertTrue(task["rejected"][task["target"]])
            self.assertTrue(task["fallback"])

    def test_history_lookups_are_explicit_and_do_not_change_cached_pages(self):
        active = json.loads(self.request("/api/active", marker="1")[2])
        first = active["tasks"][0]
        headers = {"X-Rally-Task": first["parent_task"]}
        status, _, data = self.request("/api/all", marker="1", **headers)
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in json.loads(data)["tasks"]], [first["parent_task"]])
        self.assertGreater(len(json.loads(self.request("/api/all", marker="1")[2])["tasks"]), 1)
        self.assertEqual(self.request("/api/active", marker="1", **headers)[0], 400)
        self.assertEqual(self.request("/api/all", marker="1", **{"X-Rally-Task": "bad"})[0], 400)
        self.assertEqual(self.request("/api/all", marker="1", **headers, **{"X-Rally-Before": "x"})[0], 400)

    def test_desk_summary_omits_offer_ids_and_device_bindings(self):
        row = dict(source="node-a", owner="node-b", origin_device="private",
                   handoff=dict(sender="node-a", recipient="node-b", state="accepted", id="private",
                                sender_device="private", recipient_device="private"))
        shown = dashboard.public_task(row)
        self.assertEqual(shown["owner"], row["owner"])
        self.assertEqual(shown["handoff"]["state"], "accepted")
        self.assertNotIn("private", json.dumps(shown))

    def test_browser_requests_are_local_read_only_and_explicit(self):
        for path in ("/api/active", "/api/all"):
            for args in ({}, {"marker": "0"}, {"marker": "1", "Host": "example.invalid"},
                         {"marker": "1", "Origin": "https://example.invalid"},
                         {"marker": "1", "Sec-Fetch-Site": "cross-site"},
                         {"marker": "1", "method": "POST"}):
                with self.subTest(path=path, args=args):
                    code, _, _ = self.request(path, **args)
                    self.assertIn(code, {400, 403, 405, 421, 501})

    def test_refresh_errors_are_visible_without_private_details(self):
        with patch.object(self.snapshots, "read", side_effect=RuntimeError("private-only")):
            code, headers, body = self.request("/api/active", marker="1")
        self.assertEqual(code, 503)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertTrue(json.loads(body)["error"])
        self.assertNotIn(b"private-only", body)


class PeerSnapshot(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.barrier = threading.Barrier(2, timeout=4)
        self.actions = {}

    def gather(self, request):
        body = request["body"]
        action = body["action"]
        self.actions[action] = body
        self.barrier.wait()  # Independent queries must not wait for each other's results.
        if action == "load":
            return {
                "node-a": dict(machine="node-a", state="busy", slots=4, occupied=2, queued=1, at=12,
                               available_mib=9000, spare_mib=6000, pending_mib=2000, reserve_mib=1000,
                               pools=[dict(harness="sample", model="sample", free=1, account="private-only")],
                               output="private-only"),
                "node-b": dict(unreachable=True, reason="load timeout",
                               last_known=dict(state="busy", occupied=1, at=8, debug="private-only")),
                "node-c": dict(machine="node-c", state="idle", slots=1, occupied=0, queued=0, at=14),
            }
        self.assertEqual(action, "list")
        task = dict(id="a" * 32, machine="node-a", target="node-a", project="sample", state="running",
                    created=10, retry_at=25, mib=8192, workflow="sample-check", orchestrator="Sample", parent_task="b" * 32,
                    fast=True, persistent=True, effort="ultra", brief="private-only", purpose="private-only",
                    resume_id="private-only", result=dict(content="private-only"), input_digest="private-only",
                    rejected={"node-c": ["no available slots", dict(debug="private-only")]},
                    verification=dict(confined=True, settings=dict(fast=True, prompt="private-only"),
                                      input_digest="private-only"))
        return {
            "node-a": dict(tasks=[task]),
            "node-b": dict(unreachable=True, reason="task timeout"),
            "node-c": dict(unreachable=True, reason="task view unavailable"),
        }

    def test_partial_queries_keep_reachable_data_and_distinct_failure_reasons(self):
        for history in (True, False):
            with self.subTest(history=history):
                self.actions.clear()
                data = dashboard.snapshot(self, self.home, history)
                self.assertEqual(set(self.actions), {"load", "list"})
                self.assertIs(self.actions["list"]["all"], history)
                self.assertEqual(data["machines"]["node-a"]["occupied"], 2)
                self.assertEqual(data["machines"]["node-a"]["spare_mib"], 6000)
                self.assertEqual(data["machines"]["node-a"]["pending_mib"], 2000)
                self.assertEqual(data["tasks"][0]["mib"], 8192)
                self.assertEqual(data["machines"]["node-b"]["state"], "offline")
                self.assertEqual(data["machines"]["node-b"]["last_known"]["at"], 8)
                self.assertEqual(data["machines"]["node-c"]["state"], "idle")
                self.assertEqual(data["unavailable"], {
                    "node-b": {"load": "load timeout", "tasks": "task timeout"},
                    "node-c": {"tasks": "task view unavailable"},
                })
                task, = data["tasks"]
                self.assertEqual(task["id"], "a" * 32)
                self.assertEqual(task["retry_at"], 25)
                self.assertEqual(task["workflow"], "sample-check")
                self.assertEqual(task["orchestrator"], "Sample")
                self.assertEqual(task["parent_task"], "b" * 32)
                self.assertTrue(task["fast"] and task["persistent"])
                self.assertEqual(task["rejected"], {"node-c": ["no available slots"]})
                self.assertEqual(task["verification"]["settings"], {"fast": True})
                self.assertNotIn("private-only", json.dumps(data))

    def test_local_pool_capacity_does_not_invent_provider_slots(self):
        row = dashboard.public_machine(dict(receiver_revision="new", launcher_revision="previous",
            pools=[dict(harness="sample", local_limit=1, free=1, provider_slots=None, account="private-only"),
                   dict(harness="second", provider_slots=2, free=1), None]))
        self.assertEqual(row["pools"], [dict(harness="sample", local_limit=1, free=1),
                                       dict(harness="second", provider_slots=2, free=1)])
        self.assertEqual(row["receiver_revision"], "new")
        self.assertEqual(row["launcher_revision"], "previous")

    def test_concurrent_reads_share_only_this_rounds_local_identity(self):
        config = dict(members={"node-a": "A", "caller": "C"}, workers=["node-a"])
        state = {"Self": {"ID": "C"}, "Peer": {"node-a": {"ID": "A"}}}
        gate = threading.Barrier(4, timeout=3)
        def open_local_fixture(network):
            gate.wait()
            network.open_peer("node-a")
        with patch.object(dashboard.mesh, "tailscale", return_value=state) as probe, \
                patch.object(dashboard.mesh, "address", side_effect=lambda node: node["ID"]), \
                patch.object(dashboard.mesh, "identity", side_effect=lambda ip, _: "caller" if ip=="C" else "node-a") as who, \
                patch.object(dashboard.mesh.Mesh, "connect"), ThreadPoolExecutor(max_workers=4) as pool:
            for _ in range(2):
                network = dashboard.dashboard_activity.ReadMesh(config, 1)
                list(pool.map(open_local_fixture, [network] * 4))
        self.assertEqual(probe.call_count, 2)
        self.assertEqual([c.args[0] for c in who.call_args_list].count("C"), 2)
        self.assertEqual([c.args[0] for c in who.call_args_list].count("A"), 8)

    def test_history_and_active_cache_are_separate_and_expire(self):
        snapshots = dashboard.Snapshots(config={"members": {}}, interval=10, wait=2)

        def result(network, home, history):
            return dict(tasks=[dict(id="example")] if history else [], unavailable={}, machines={})

        with patch.object(dashboard, "snapshot", side_effect=result) as read, \
                patch.object(dashboard.time, "monotonic", return_value=1) as clock:
            active = json.loads(snapshots.read(False))
            self.assertFalse(active["demo"])
            self.assertEqual(active["tasks"], [])
            self.assertTrue(json.loads(snapshots.read(True))["tasks"])
            self.assertEqual(active, json.loads(snapshots.read(False)))
            self.assertEqual(read.call_count, 2)
            clock.return_value += 11
            snapshots.read(False)
            self.assertEqual(read.call_count, 3)


class CapacityHistory(unittest.TestCase):
    def test_weekly_quota_needs_a_consistent_dated_reading(self):
        measured = dict(quota_at=100, quota_pct=25, quota_until=125, quota_resets_at=160,
                        weekly_pct=55, weekly_resets_at=210)
        self.assertEqual(dashboard_resources.quota(measured), measured)
        for changes in (dict(quota_at=None), dict(quota_pct=None), dict(weekly_pct=5),
                        dict(weekly_resets_at=121), dict(quota_resets_at=120), dict(quota_until=90)):
            result = dashboard_resources.quota(measured | changes)
            self.assertFalse({"weekly_pct", "weekly_resets_at"} & result.keys())

    def test_numeric_fields_only_and_no_incoming_history_or_accounts(self):
        row = dashboard.public_machine(dict(cpu_pct=54.2, total_mib=400, swap_total_mib=0,
            swap_used_mib=-5, cpu_pressure_pct=101, io_pressure_pct=False, memory_pressure_pct=float("nan"),
            resource_history=[{"at": 6, "private": "hidden"}], pools=[dict(harness="sample",
                registration_warning="Optional drift", quota_pct=0, quota_at=5, quota_until=7,
                quota_resets_at=99, weekly_pct=52, weekly_resets_at=150, account="sample-hidden", windows=[{"id": "hidden"}]),
                dict(quota_pct="hidden", quota_at={}, quota_until=True, quota_resets_at=float("inf"),
                     weekly_pct=101, weekly_resets_at="hidden", registration_warning=["hidden"])]))
        self.assertEqual({k: row[k] for k in dashboard_resources.METRICS if k in row},
                         dict(cpu_pct=54.2, total_mib=400, swap_total_mib=0))
        self.assertEqual(row["pools"], [dict(harness="sample", registration_warning="Optional drift",
                                            quota_pct=0, quota_at=5, quota_until=7, quota_resets_at=99,
                                            weekly_pct=52, weekly_resets_at=150), {}])
        self.assertNotIn("resource_history", row)
        self.assertNotIn("hidden", json.dumps(row, allow_nan=False))
        task = dashboard.public_task(dict(automatic=True, revisions=2, moved_from="node-a", corrections=["hidden"]))
        self.assertEqual(task, dict(automatic=True, revisions=2, moved_from="node-a"))

    def test_only_active_reads_contribute_distinct_worker_probe_times(self):
        snaps = dashboard.Snapshots(config={"members": {}}, interval=10, wait=2)
        self.addCleanup(snaps.close)
        at = 99

        def result(network, home, history):
            row = dict(state="busy", at=at, occupied=2, cpu_pct=60)
            return dict(tasks=[], unavailable={}, machines={"node-a": row})

        def read(history=False):
            snaps.cache.clear()
            return json.loads(snaps.read(history))["machines"]["node-a"].get("resource_history")

        with patch.object(dashboard, "snapshot", side_effect=result), \
                patch.object(dashboard.time, "time", return_value=120):
            first = read()
            self.assertEqual(first, [dict(at=99, cpu_pct=60, occupied=2)])
            self.assertEqual(read(), first)
            at = 100
            self.assertIsNone(read(True))
            at = 101
            self.assertEqual([sample["at"] for sample in read()], [99, 101])

    def test_history_excludes_stale_and_missing_data_and_expires(self):
        resources = dashboard_resources
        history = resources.History()

        def observe(at, **kwargs):
            row = dict(dict(at=at, state="idle", cpu_pct=7, provider="hidden"), **kwargs)
            history.attach({"node-a": row}, at)
            return row.get("resource_history")

        end = resources.MAX_SAMPLES + 23
        for at in range(1, end + 1):
            recent = observe(at)
        self.assertEqual(len(recent), resources.MAX_SAMPLES)
        self.assertEqual(recent[-1], dict(at=end, cpu_pct=7))
        self.assertEqual(observe(end + 1, stale_at=end), recent)
        self.assertEqual(observe(end + 2, unreachable=True), recent)
        self.assertEqual(observe(end + 3, state="unknown"), recent)
        self.assertEqual(observe(end + 4, cpu_pct=None), recent)
        self.assertIsNone(observe(end + resources.MAX_AGE + 1, state="offline"))
        observe(end + resources.MAX_AGE + 2)
        history.attach({}, end + resources.MAX_AGE + 3)
        self.assertFalse(history.samples)


class ActiveQueries(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=home))
        config = dict(members={"node-a": "A", "node-b": "B", "caller": "C"},
                      workers=["node-a", "node-b"])
        self.views = dashboard.Snapshots(config, interval=5, wait=12)
        self.addCleanup(self.views.close)
        self.ready = threading.Event()
        self.addCleanup(self.ready.set)
        self.calls = []
        self.slow = set()
        self.failed = set()
        self.broken = set()
        self.enterContext(patch.object(dashboard.mesh.Mesh, "call", side_effect=self.call))

    def call(self, name, message):
        key = name, message["body"]["action"]
        self.calls.append(key)
        if key in self.slow and not self.ready.wait(4):
            raise TimeoutError("worker timeout")
        if key in self.broken:
            raise AttributeError("private-only")
        if key in self.failed:
            raise OSError("connection refused")
        if key[1] == "load":
            return dict(machine=name, state="busy", slots=4, occupied=1, at=123, output="private-only",
                        terminal_stream=True, spare_mib=1234)
        return dict(tasks=[dict(id=name[-1] * 32, project="sample", state="running",
                                machine=name, created=1, purpose="private-only")])

    def test_initial_view_does_not_wait_for_slow_load_or_tasks(self):
        self.slow.update([("node-b", "load"), ("node-a", "list")])
        partial = json.loads(self.views.read(False))
        self.assertEqual(partial["refreshing"], ["node-a", "node-b"])
        self.assertEqual(partial["machines"]["caller"]["role"], "initiator-only")
        self.assertEqual(partial["machines"]["node-a"]["occupied"], 1)
        self.assertEqual(partial["machines"]["node-b"]["state"], "checking")
        self.assertNotIn("unreachable", partial["machines"]["node-b"])
        self.assertEqual([t["machine"] for t in partial["tasks"]], ["node-b"])
        self.assertEqual(set(partial["unavailable"]["node-a"]), {"tasks"})
        self.assertEqual(set(partial["unavailable"]["node-b"]), {"load"})
        self.assertNotIn("private-only", json.dumps(partial))
        # Another tab and a scheduled refresh share unfinished reads.
        self.assertEqual(json.loads(self.views.read(False)), partial)
        self.assertEqual(len(self.calls), 4)
        self.views.activity.next_refresh = 0
        self.views.read(False)
        self.assertEqual(self.calls.count(("node-a", "load")), 2)
        self.assertEqual(self.calls.count(("node-b", "load")), 1)
        self.assertEqual(self.calls.count(("node-a", "list")), 1)
        self.ready.set()
        for name, action in self.slow:
            self.views.activity.calls[action][name].result(timeout=1)
        final = json.loads(self.views.read(False))
        self.assertNotIn("refreshing", final)
        self.assertEqual(final["unavailable"], {})
        self.assertEqual(final["machines"]["node-b"]["state"], "busy")
        self.assertEqual(len(final["tasks"]), 2)
        self.assertEqual(len(self.calls), 6)

    def test_late_failure_retains_only_dated_observation(self):
        self.views.read(False)
        self.views.cache.clear()
        self.failed.add(("node-a", "load"))
        self.slow.update(self.failed)
        first = json.loads(self.views.read(False))["machines"]["node-a"]
        self.assertEqual(first["state"], "busy")
        self.assertIn("stale_at", first)
        self.assertNotIn("terminal_stream", first)
        self.ready.set()
        self.views.activity.calls["load"]["node-a"].result(timeout=1)
        data = json.loads(self.views.read(False))
        self.assertNotIn("refreshing", data)
        self.assertEqual(data["unavailable"], {"node-a": {"load": "connection refused"}})
        offline = data["machines"]["node-a"]
        self.assertEqual(offline["state"], "offline")
        self.assertEqual(offline["last_known"]["occupied"], 1)
        self.assertNotIn("slots", offline)
        self.assertNotIn("private-only", json.dumps(data))
        self.assertNotIn("terminal_stream", offline["last_known"])
        self.ready.clear()
        self.views.cache.clear()
        checking = json.loads(self.views.read(False))
        self.assertEqual(checking["machines"]["node-a"]["state"], "offline")
        self.assertEqual(checking["failed"], ["node-a"])
        self.assertEqual(checking["refreshing"], ["node-a"])

    def test_rechecking_a_slow_worker_shares_dated_rows_until_completion(self):
        initial = json.loads(self.views.read(False))
        self.views.cache.clear()
        self.slow.update([("node-b", "load"), ("node-b", "list")])
        self.failed.add(("node-a", "list"))
        self.views.activity.next_refresh = 0
        partial = json.loads(self.views.read(False))
        self.assertEqual(partial["refreshing"], ["node-b"])
        self.assertEqual(partial["failed"], ["node-a"])
        b = partial["machines"]["node-b"]
        self.assertEqual(b["state"], "busy")
        self.assertEqual(b["occupied"], 1)
        self.assertEqual(b["spare_mib"], 1234)
        self.assertLessEqual(b["stale_at"], initial["at"])
        self.assertNotIn("terminal_stream", b)
        self.assertNotIn("stale_at", partial["machines"]["node-a"])
        self.assertNotIn("private-only", json.dumps(partial))
        task, = partial["tasks"]
        self.assertEqual(task["machine"], "node-b")
        self.assertLessEqual(task["stale_at"], initial["at"])
        self.assertEqual(partial, json.loads(self.views.read(False)))
        self.ready.set()
        for name, action in self.slow:
            self.views.activity.calls[action][name].result(timeout=1)
        final = json.loads(self.views.read(False))
        self.assertNotIn("refreshing", final)
        self.assertNotIn("stale_at", final["tasks"][0])
        self.assertTrue(final["machines"]["node-b"]["terminal_stream"])

    def test_only_the_pending_query_is_stale_and_it_expires(self):
        self.views.read(False)
        self.views.cache.clear()
        self.slow.add(("node-b", "list"))
        initial = json.loads(self.views.read(False))
        self.assertEqual(len(initial["tasks"]), 2)
        self.assertNotIn("stale_at", initial["machines"]["node-b"])
        self.assertEqual([t["machine"] for t in initial["tasks"] if "stale_at" in t], ["node-b"])
        clock = dashboard.time.monotonic() + 20
        with patch.object(dashboard.time, "monotonic", return_value=clock):
            expired = json.loads(self.views.read(False))
        self.assertEqual([t["machine"] for t in expired["tasks"]], ["node-a"])
        self.assertEqual(expired["refreshing"], ["node-b"])

    def test_paused_collection_finishes_without_restarting_other_workers(self):
        self.slow.add(("node-b", "load"))
        initial = json.loads(self.views.read(False))
        self.views.activity.next_refresh = 0
        self.assertEqual(initial, json.loads(self.views.read(False, collect=True)))
        self.ready.set()
        self.views.activity.calls["load"]["node-b"].result(timeout=1)
        self.assertNotIn("refreshing", json.loads(self.views.read(False, collect=True)))
        self.assertEqual(len(self.calls), 4)

    def test_unexpected_peer_failure_is_local_redacted_and_recoverable(self):
        self.broken.add(("node-a", "list"))
        first = json.loads(self.views.read(False))
        self.assertEqual(first["unavailable"], {"node-a": {"tasks": "Invalid worker response"}})
        self.assertNotIn("private-only", json.dumps(first))
        self.assertEqual(len(first["tasks"]), 1)
        self.broken.clear()
        self.views.cache.clear()
        self.assertEqual(len(json.loads(self.views.read(False))["tasks"]), 2)
