"""Exercise process ownership, durable opt-in, drain and crash recovery."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock

from tools.dispatcher import restart_proof, supervision


ENTRY = Path(__file__).resolve().parents[1] / "tools" / "dispatch.py"


class SupervisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.desk = self.home / "workspace" / "rally"
        self.root = self.desk / ".dispatcher"
        self.root.mkdir(parents=True)
        self.config = self.desk / "dispatcher.json"
        self.config.write_text(json.dumps(dict(desk_root=str(self.desk), desk_name=os.uname().nodename,
                                               state=str(self.root), nodes={}, jobs={}, interval=30)))

    def cli(self, action):
        result = subprocess.run([sys.executable, "-I", ENTRY, "--config", self.config, action],
                                env=dict(os.environ, HOME=str(self.home)), capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_owner_lock_and_pause(self):
        launch = Mock()
        (self.root / "dispatcher.pid").write_text(json.dumps(dict(pid=os.getpid())))
        self.assertIsNone(supervision.status(self.root)["pid"])
        self.assertFalse(supervision.manage(self.root, "watchdog", launch)["enabled"])
        with supervision.owner(self.root) as service:
            self.assertEqual(supervision.status(self.root)["pid"], os.getpid())
            with self.assertRaises(BlockingIOError), supervision.owner(self.root, once=True):
                self.fail("second cycle admitted")
            self.assertTrue(supervision.manage(self.root, "stop", launch)["running"])
            with self.assertRaises(ValueError):
                supervision.manage(self.root, "start", launch)
            self.assertTrue(service.sleep(60))
        with self.assertRaises(ValueError), supervision.owner(self.root):
            self.fail("paused service restarted")
        self.assertFalse(supervision.manage(self.root, "watchdog", launch)["running"])
        (self.root / "watchdog.json").write_text('"enabled"')
        with self.assertRaises(ValueError):
            supervision.manage(self.root, "watchdog", launch)
        launch.assert_not_called()

    def test_real_cli_concurrent_start_drain_and_persistent_stop(self):
        self.assertFalse(self.cli("watchdog")["running"])
        try:
            with ThreadPoolExecutor(max_workers=3) as pool:
                starts = list(pool.map(self.cli, ["start"] * 3))
            self.assertEqual(len({s["pid"] for s in starts}), 1)
            self.assertTrue(all(s["enabled"] and s["running"] for s in starts))
            self.assertEqual(self.cli("watchdog")["pid"], starts[0]["pid"])
            self.assertTrue((self.root / "latest.json").exists())
        finally:
            self.assertFalse(self.cli("stop")["enabled"])
            deadline = time.monotonic() + 5
            while self.cli("service-status")["running"]:
                if time.monotonic() > deadline:
                    self.fail("service did not drain")
                time.sleep(0.05)
        self.assertFalse(self.cli("watchdog")["running"])

    def test_config_edit_hot_reloads_without_stop_start(self):
        config = json.loads(self.config.read_text())
        config["interval"] = 0.2
        self.config.write_text(json.dumps(config))
        started = self.cli("start")
        try:
            config["jobs"] = {"example": {}}
            self.config.write_text(json.dumps(config))
            deadline = time.monotonic() + 10
            while True:
                latest = json.loads((self.root / "latest.json").read_text())
                if latest.get("config_reloaded_at"):
                    break
                if time.monotonic() > deadline:
                    self.fail("config edit was not hot-reloaded")
                time.sleep(0.05)
            state = self.cli("service-status")
            self.assertTrue(state["enabled"] and state["running"])
            self.assertEqual(state["pid"], started["pid"])
            self.config.write_text("{malformed")
            deadline = time.monotonic() + 10
            while True:
                latest = json.loads((self.root / "latest.json").read_text())
                if latest.get("config_reload_error"):
                    break
                if time.monotonic() > deadline:
                    self.fail("malformed config edit was not reported")
                time.sleep(0.05)
            state = supervision.status(self.root)
            self.assertTrue(state["enabled"] and state["running"])
            self.assertEqual(state["pid"], started["pid"])
        finally:
            self.config.write_text(json.dumps(config))
            self.cli("stop")
            deadline = time.monotonic() + 5
            while self.cli("service-status")["running"]:
                if time.monotonic() > deadline:
                    self.fail("service did not drain")
                time.sleep(0.05)
        actions = [json.loads(line)["action"]
                   for line in (self.root / "control.log").read_text().splitlines()]
        self.assertEqual(actions, ["start", "stop"])

    def test_watchdog_reports_restart_verified_and_stale(self):
        # Enabled but not running (the post-reboot shape): one tick restarts
        # and verifies; the next tick is a verified no-op.
        (self.root / "watchdog.json").write_text("true")
        try:
            first = self.cli("watchdog")
            self.assertTrue(first["restarted"] and first["verified"] and first["running"])
            second = self.cli("watchdog")
            self.assertFalse(second["restarted"])
            self.assertTrue(second["verified"])
            self.assertEqual(second["pid"], first["pid"])
            self.assertFalse(second["stale"])
        finally:
            self.cli("stop")
            deadline = time.monotonic() + 5
            while self.cli("service-status")["running"]:
                if time.monotonic() > deadline:
                    self.fail("service did not drain")
                time.sleep(0.05)
        # A running owner with a frozen cycle timestamp is stale, and a
        # watchdog tick reports it instead of calling it healthy or
        # replacing it.
        (self.root / "watchdog.json").write_text("true")
        with supervision.owner(self.root) as service:
            service.data["last_cycle"] = time.time() - 10000
            from tools.dispatcher.scope import atomic
            atomic(self.root / "dispatcher.pid", service.data)
            state = supervision.status(self.root, interval=30)
            self.assertTrue(state["running"] and state["stale"])
            self.assertGreater(state["cycle_age_seconds"], 9000)
            launch = Mock()
            tick = supervision.manage(self.root, "watchdog", launch, interval=30)
            self.assertTrue(tick["stale"])
            self.assertFalse(tick["restarted"] or tick["verified"])
            launch.assert_not_called()

    def test_heartbeat_advances_cycle_stamp(self):
        # A long cycle beats at phase boundaries; the stamp moves and the
        # owner never reads stale while progress continues.
        with supervision.owner(self.root) as service:
            service.data["last_cycle"] = time.time() - 10000
            from tools.dispatcher.scope import atomic
            atomic(self.root / "dispatcher.pid", service.data)
            self.assertTrue(supervision.status(self.root, interval=30)["stale"])
            service.heartbeat()
            state = supervision.status(self.root, interval=30)
            self.assertTrue(state["running"])
            self.assertFalse(state["stale"])
            self.assertLess(state["cycle_age_seconds"], 60)

    def test_pending_send_survives_dispatcher_kill(self):
        output = restart_proof.rehearse(self.root)
        evidence = json.loads(Path(output["evidence"]).read_text())
        self.assertTrue(evidence["pending_at_crash"])
        self.assertTrue(evidence["acknowledged"])
        self.assertEqual(evidence["launches"], 1)
        self.assertEqual(evidence["accepted"], 1)
        self.assertFalse(evidence["duplicate_accepted"])
        self.assertTrue(evidence["stopped"])
        self.assertFalse((self.root / "dispatcher.sqlite").exists())
