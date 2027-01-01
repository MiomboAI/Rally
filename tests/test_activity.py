"""Advisory observations only. No attachment, agent, real tmux or process control."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tools.dispatcher import activity, dashboard, darwin_terminal, queue_reasons, scope, session_probe, terminal


class SessionActivity(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.row = dict(state="running", phase="running", verification=dict(confined=True), scope="read-only")
        self.sample = dict(version=1, state="private", observed_at=self.now, valid_until=self.now + 90,
                           signal="terminal", last_activity_at=self.now, label="private", text="private")

    def test_observation_and_expiry_are_decided_locally(self):
        for quiet, expected in ((0, "working"), (299, "working"), (300, "idle"), (3599, "idle"),
                                (3600, "possibly_stalled")):
            task = dict(self.row, activity=dict(self.sample, last_activity_at=self.now - quiet))
            public = dashboard.public_task(task)
            self.assertEqual(public["activity"]["state"], expected)
            self.assertEqual(public["state"], "running")
            self.assertNotIn("private", str(public))
            self.assertEqual(public["guidance"]["action"], "inspect_session" if quiet == 3600 else "none")
            self.assertEqual(activity.public(task, now=self.now + 90)["state"], "unknown")
            self.assertEqual(queue_reasons.guidance(task, now=self.now + 90)["action"], "none")

    def test_bad_timestamps_and_unknown_signals_never_suggest_intervention(self):
        for update in [dict(observed_at=self.now + 16), dict(last_activity_at=self.now + 1),
                       dict(valid_until=self.now + 121), dict(observed_at=True), dict(last_activity_at=float("nan")),
                       dict(signal=["question"]), dict(signal="private"), dict(last_activity_at=0)]:
            task = dict(self.row, activity=dict(self.sample, **update))
            self.assertEqual(activity.public(task, now=self.now),
                             dict(version=1, state="unknown", signal="unavailable"))
        for fields in (dict(verification=None), dict(verification={"confined": 1}), dict(draining=True),
                       dict(state="queued"), dict(state="cancelled"), dict(state="held"), dict(phase="starting"),
                       dict(blocker="unverified"), dict(state="unrecognized")):
            task = dict(self.row, activity=dict(self.sample, signal="review"), **fields)
            self.assertNotIn("activity", dashboard.public_task(task))
        for signal in ("question", "changes"):
            self.assertNotIn("activity", dashboard.public_task(dict(self.row, activity=dict(self.sample, signal=signal))))

    def test_cpu_activity_requires_two_current_monotone_counters(self):
        initial = session_probe.point(6000, 1, 10, 5)
        for now, value in ((6004, 9000000), (6005, 250004), (6005, 0), (6121, 20000000), (6005, None)):
            self.assertEqual(session_probe.point(now, 1, 10, value, initial)["last"], 10)
        early = initial
        for offset in range(1, 6):
            early = session_probe.point(6000 + offset, 1, 10, 5 + offset * 50000, early)
        self.assertEqual(early["signal"], "cpu")
        busy = session_probe.point(6005, 1, 10, 250005, initial)
        self.assertEqual((busy["last"], busy["signal"]), (6005, "cpu"))
        self.assertEqual(session_probe.point(6020, 1, 10, 250105, busy)["signal"], "cpu")
        self.assertEqual(session_probe.point(6020, 1, 6019, 250105, busy)["signal"], "terminal")
        self.assertIsNone(session_probe.point(6005, 100, 99))
        self.assertIsNone(session_probe.point(6005, 100, 6010))


class PassiveProbe(unittest.TestCase):
    def setUp(self):
        self.run_id = "a"*32
        self.row = dict(run=self.run_id, task="b"*32, generation=3, started=2, session="project-g3", mib=512)
        self.store = SimpleNamespace(clock=lambda: 2000, rows=lambda *unused: [self.row])

    def observe(self, system="Linux"):
        return session_probe.observe(self.store, "node", system, {}, 60)

    def test_exact_linux_attempt_single_census_and_no_terminal_reads(self):
        active = (self.row["session"], self.run_id, 512)
        data = b"unrelated|1|0|1|1|1899\nproject-g3|124|0|1|1|1400\n"
        with (patch.object(terminal, "tmux", return_value=data) as tmux,
              patch.object(terminal, "active", return_value=active) as identify,
              patch.object(terminal, "supervised", return_value=True) as verified,
              patch.object(session_probe, "_usage", return_value=256)):
            self.assertEqual(self.observe(), {self.run_id: dict(last=1400, signal="terminal",
                             observed=2000, expires=2060, usage=256, baseline=2000)})
            tmux.assert_called_once_with("list-panes", "-a", "-F", session_probe.FORMAT)
            verified.assert_called_once_with("124", self.run_id, 512)
            verified.return_value = False
            self.assertFalse(self.observe())
            verified.return_value = True
            identify.return_value = ("project-g3", "other", 512)
            self.assertFalse(self.observe())
            identify.return_value = active
            for invalid in (data + data, data.replace(b"|0|", b"|1|"), b"", b"no pid", b"project-g3|2|0|1|2|90"):
                tmux.return_value = invalid
                self.assertFalse(self.observe())
            tmux.side_effect = OSError()
            self.assertFalse(self.observe())

    def test_cpu_read_is_bound_to_the_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            group = root / scope.unit(self.run_id)
            group.mkdir()
            (group / "cpu.stat").write_text("usage_usec 50000\nuser_usec 10000\n")
            with (patch.object(terminal, "children", return_value=["2"]),
                  patch.object(scope, "CGROUPS", root), patch.object(scope, "group", return_value=group)):
                self.assertEqual(session_probe._usage("1", self.run_id), 50000)
                self.assertIsNone(session_probe._usage("1", "b"*32))

    def test_native_reads_only_identity_and_timestamp_and_rechecks(self):
        verify = Mock()
        prefix = ("tmux", "-N", "-S", "existing-socket")
        binding = (prefix, "project-g3", "%1", "verified", verify)
        with (patch.object(darwin_terminal, "attachment", return_value=binding),
              patch.object(session_probe.subprocess, "run", return_value=SimpleNamespace(stdout="verified|1000")) as run):
            self.assertEqual(self.observe("Darwin")[self.run_id]["last"], 1000)
            verify.assert_called_once_with()
            self.assertEqual(run.call_args.args[0], [*prefix, "display-message", "-p", "-t", "%1",
                                                     terminal.IDENTITY + "|#{window_activity}"])
            run.return_value.stdout = "different|1200"
            self.assertFalse(self.observe("Darwin"))
            run.return_value.stdout = "verified|1100"
            verify.side_effect = terminal.Unavailable("changed")
            self.assertFalse(self.observe("Darwin"))
