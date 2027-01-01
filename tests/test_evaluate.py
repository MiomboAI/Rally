"""Exercise offline scoring without machine configuration or external programs."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import evaluate


class EvaluationTests(unittest.TestCase):
    def test_readme_scenario_count_tracks_the_suite(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
        count = len(evaluate.SCENARIOS)
        self.assertIn(f"/badge/scenarios-{count}-", readme)
        self.assertIn(f'alt="Offline evaluations, {count} scenarios"', readme)

    def test_offline_report_without_site_packages_or_external_commands(self):
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / "dispatcher.json"
            path.write_text("invalid deployment must never be read")
            result = subprocess.run([sys.executable, "-I", "-S", evaluate.__file__],
                                    env=dict(os.environ, HOME=home, PATH="", TMPDIR=home), cwd=home,
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            self.assertEqual(list(Path(home).iterdir()), [path])
        report = json.loads(result.stdout)
        self.assertEqual(report["mode"], "offline")
        self.assertEqual(report["passed"], report["total"])
        self.assertEqual(report["total"], len(evaluate.SCENARIOS))
        evidence = {key: row["evidence"] for key, row in report["scenarios"].items() if row["passed"]}
        self.assertEqual(set(evidence), set(evaluate.SCENARIOS))
        self.assertTrue(all(evidence.values()))
        audit = evidence["conformance"]
        self.assertEqual(audit["passed"], len(audit["checks"]))
        self.assertEqual(audit["total"], audit["passed"])
        self.assertGreater(audit["total"], 0)
        self.assertEqual(evidence["handoff"]["sends"], 1)
        self.assertEqual(evidence["restart"]["launches"], 1)
        self.assertTrue(evidence["registrations"]["conflict_preserved"])
        self.assertEqual(evidence["private_plan"]["orders"], 2)
        self.assertTrue(evidence["private_plan"]["incomplete_review_blocked"])
        self.assertTrue(evidence["quota_windows"]["expired_hidden"])
        self.assertEqual(evidence["desks"]["tasks"], 1)
        self.assertTrue(evidence["desks"]["ownership_transferred"])
        self.assertTrue(evidence["desks"]["original_source_preserved"])
        self.assertTrue(evidence["sender_inbox"]["private_to_sender"])
        self.assertTrue(evidence["sender_inbox"]["partial_reported"])
        self.assertTrue(evidence["sender_inbox"]["local_archive"])
        self.assertEqual(evidence["resource_signals"]["probes"], 3)
        self.assertTrue(evidence["resource_signals"]["admission_unchanged"])
        rollback = evidence["rollback"]
        self.assertEqual(rollback["starts"], 2)
        self.assertTrue(rollback["pending_at_pause"])
        self.assertTrue(rollback["snapshot_preserved"])
        self.assertTrue(rollback["previous_reader"])
        self.assertEqual(rollback["new_projections"], 0)
        self.assertEqual(rollback["attempts"], 1)
        self.assertEqual(rollback["accepted"], 1)
        self.assertFalse(rollback["duplicate_accepted"])

    def test_partial_conformance_keeps_evidence_and_runs_remaining_scenarios(self):
        failed = dict(passed=0, total=1, checks=[dict(check="sample", passed=False)])
        scenarios = {"conformance": evaluate.audit, "hygiene": evaluate.hygiene}
        out = StringIO()
        with patch.object(evaluate, "SCENARIOS", scenarios), redirect_stdout(out), \
                patch.object(evaluate.conformance, "audit", return_value=failed):
            self.assertEqual(evaluate.main(), 1)
        report = json.loads(out.getvalue())
        self.assertEqual((report["passed"], report["total"]), (1, 2))
        self.assertEqual(report["scenarios"]["conformance"]["evidence"], failed)
        self.assertTrue(report["scenarios"]["hygiene"]["passed"])

    def test_empty_evaluation_is_not_a_pass(self):
        with patch.object(evaluate, "SCENARIOS", {}), redirect_stdout(StringIO()):
            self.assertEqual(evaluate.main(), 1)
