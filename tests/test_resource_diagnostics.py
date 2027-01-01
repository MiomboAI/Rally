"""Host observations should explain a gate, never lift it."""
import json
import time
import unittest

from tools.dispatcher import cli_views, dashboard, resource_diagnostics as diag, resources


class Diagnostics(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.window = diag.Window()
        self.row = dict(state="busy", at=self.now, probe_until=self.now + 60,
                        load=6, max_load=4, occupied=2, slots=4, cpu_pct=18,
                        available_mib=1600, reserve_mib=1024, pending_mib=0, spare_mib=576)

    def observe(self, offset, **data):
        now = self.now + offset
        row = dict(self.row, at=now, probe_until=now + 45) | data
        return diag.describe(row, self.window.observe(row, now), now=now)

    def test_only_three_spaced_consecutive_readings_show_sustained_pressure(self):
        for offset in [0, 0, 8, 12, 15, 15]:
            self.assertFalse(self.observe(offset)["sustained"])
        at = self.observe(30, cpu_pct=95)
        self.assertEqual(at["current"], ["load", "cpu_busy"])
        self.assertEqual(at["sustained"], ["load"])
        self.assertEqual(at["since"], self.now)
        self.assertEqual(3, at["samples"])
        self.assertEqual(self.observe(45, load=2, cpu_pct=98)["sustained"], [])
        self.assertEqual(self.observe(60, cpu_pct=91)["sustained"], ["cpu_busy"])
        self.assertEqual(self.observe(75, max_load=5)["samples"], 1)
        self.assertEqual(self.observe(250, max_load=5)["samples"], 1)
        self.assertEqual(self.observe(160, max_load=5)["samples"], 1)

    def test_early_clear_breaks_a_streak_without_counting_as_a_sample(self):
        self.observe(0)
        self.observe(15)
        self.observe(23, load=0)
        self.assertFalse(self.observe(30)["sustained"])
        self.assertFalse(self.observe(45)["sustained"])
        self.assertEqual(self.observe(60)["sustained"], ["load"])

    def test_current_gates_and_advisories_stay_separate(self):
        row = dict(self.row, load=3, cpu_pct=95, cpu_pressure_pct=51, memory_pressure_pct=20, io_pressure_pct=77)
        gate = resources.host_gate(row)
        view = dashboard.public_machine(row)
        self.assertEqual(view["host_gate"], gate)
        self.assertEqual(gate["state"], "open")
        self.assertEqual(view["diagnostics"]["current"], ["cpu_busy", "cpu_stall", "memory_stall", "io_stall"])
        self.assertTrue(all("advisory" in note for note in view["resource_notes"]))
        row.update(pending_mib=540, spare_mib=36, occupied=4, load=8)
        text = cli_views.render("load", {"machines": {"office-pc": row}})
        for label in ("4 of 4 session slots", "36 MiB spare", "540 newly granted", "Load 8.00", "CPU stalls 51%"):
            self.assertIn(label, text)
        self.assertEqual(resources.host_gate(row)["reason_codes"], ["load", "session_limit", "memory"])

    def test_invalid_unknown_or_stale_probes_cannot_supply_evidence(self):
        self.observe(0)
        self.observe(15)
        self.assertFalse(self.observe(30, state="unknown"))
        self.assertEqual(self.observe(45)["samples"], 1)
        for data in [dict(unreachable=True), dict(stale_at=self.now), dict(probe_until=self.now-1),
                     dict(state="initiator-only"), dict(at=self.now+90), dict(at=True), dict(at=self.now-999)]:
            model = dashboard.public_machine(self.row | data)
            self.assertNotIn("diagnostics", model)
            self.assertNotIn("resource_notes", model)
        for info in (dict(since=self.now, samples=3, sustained=["load"]),
                     dict(since=self.now-30, samples=True, sustained=["load"]),
                     dict(since=self.now-30, samples=3, sustained=["cpu_busy", "private"])):
            row = dict(self.row, diagnostics=dict(at=self.now, **info), cpu_pct=200)
            clean = dashboard.public_machine(row)
            self.assertEqual(clean["diagnostics"]["sustained"], [])
            self.assertNotIn("private", json.dumps(clean))
            self.assertNotIn("CPU busy", str(clean))
