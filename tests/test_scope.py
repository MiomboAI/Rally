"""Verify the scope is in the pane, wraps confinement and never wraps tmux."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.dispatcher import scope


class ScopeTests(unittest.TestCase):
    def test_unchanged_samples_only_write_heartbeats_but_never_defer_events_or_exit(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(scope.subprocess, "Popen") as popen:
            root = Path(tmp)
            run = "2" * 32
            status = root / run / "status.json"
            writes = []
            now = 0
            atomic = scope.atomic

            def publish(path, data):
                if path == status:
                    writes.append((now, data.get("peak_bytes"), data.get("memory_events", {}).get("oom_kill")))
                atomic(path, data)

            def wait(**kwargs):
                nonlocal now
                now += 1
                if now == 1:
                    atomic(root / run / "limits.json", {"cgroup": str(root)})
                if now == 15:
                    atomic(root / run / "last.json", {})
                    return 0
                raise subprocess.TimeoutExpired("fixture", 0.2)

            def measurement(_):
                return dict(peak_bytes=1024 if now < 3 else 2048,
                            memory_events={"oom_kill": int(now >= 4)}, observed=now)

            popen.return_value.wait.side_effect = wait
            with patch.object(scope.time, "monotonic", side_effect=lambda: now), \
                 patch.object(scope, "atomic", side_effect=publish), \
                 patch.object(scope, "metrics", side_effect=measurement), \
                 patch.object(scope, "population", return_value=False):
                self.assertEqual(scope.supervise(run, 512, ["fixture"], root), 0)
            self.assertEqual(writes, [(0, None, None), (1, 1024, 0), (3, 2048, 0), (4, 2048, 1),
                                      (14, 2048, 1), (15, 2048, 1)])
            self.assertTrue(json.loads(status.read_text())["ended"])

    def test_limits_and_identity(self):
        props = scope.properties(512)
        self.assertEqual(props["MemoryHigh"], "384M")
        self.assertEqual(props["MemoryMax"], "512M")
        self.assertEqual(props["OOMPolicy"], "kill")
        with self.assertRaises(ValueError):
            scope.pane("bad/identity", 512, ["true"])
        with self.assertRaises(ValueError):
            scope.properties(0)

    def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(scope.subprocess, "Popen") as popen:
            popen.side_effect = OSError("no manager")
            args = ("a" * 32, 512, ["workload"], Path(tmp))
            with self.assertRaises(OSError):
                scope.supervise(*args)
            cmd = popen.call_args.args[0]
            self.assertEqual(cmd[:3], ["systemd-run", "--user", "--scope"])
            self.assertIn("MemoryMax=512M", cmd)
            self.assertIn("TasksMax=256", cmd)
            self.assertEqual(cmd[-1], "workload")
            with self.assertRaises(FileExistsError):
                scope.supervise(*args)
            popen.assert_called_once()

    def test_finalization_waits_for_descendants(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(scope.subprocess, "Popen") as popen:
            root = Path(tmp)
            run = "1" * 32
            (root / "cgroup.events").write_text("populated 1")
            (root / "memory.events").write_text("oom_kill 0")
            (root / "memory.peak").write_text("1024")

            def exited(**kwargs):
                scope.atomic(root / run / "limits.json", {"cgroup": str(root)})
                scope.atomic(root / run / "last.json", {})
                return 0

            popen.return_value.wait.side_effect = exited
            with patch.object(scope.time, "sleep", side_effect=lambda _: (root / "cgroup.events").write_text("populated 0")) as wait:
                self.assertEqual(scope.supervise(run, 512, ["fixture"], root), 0)
                wait.assert_called_once()

    def test_maximum_order_brief_is_bound_without_passing_through_tmux(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(scope, "STATE", Path(tmp)):
            run = "a" * 32
            path = scope.STATE / "admission" / run / "brief"
            path.parent.mkdir(parents=True)
            brief = ("line\n" * 3276) + "done"
            self.assertEqual(len(brief.encode()), 16384)
            command = [sys.executable, "-I", str(scope.HERE.parents[1] / "rally_sandbox.py"),
                       "--run-id", run, "--scope", "read-only", "--", "harness", "--",
                       brief + " Write a review.\n"]
            argv = scope.pane(run, 512, command)
            self.assertLess(sum(len(arg.encode()) + 1 for arg in argv), 4096)
            self.assertNotIn(brief, str(argv))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                scope.pane(run, 512, command)
            with patch.object(scope, "supervise") as supervise:
                scope.main(argv[3:])
                supervise.assert_called_once_with(run, 512, command)
                path.write_text("changed")
                with self.assertRaisesRegex(ValueError, "different brief"):
                    scope.main(argv[3:])
                supervise.assert_called_once()

    def test_pane_command(self):
        argv = scope.pane("b" * 32, 512, [sys.executable, "-I", "rally_sandbox.py", "--", "workload"])
        self.assertLess(argv.index("watch"), argv.index("rally_sandbox.py"))
        self.assertEqual(argv[-1], "workload")
