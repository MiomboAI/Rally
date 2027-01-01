"""Explain host gates and sustained resource pressure without changing admission."""
from __future__ import annotations

import time

from . import resources
from .pressure import GAP, HORIZON

# Utilization and PSI are advisory. The only hard limits come from host_gate.
SIGNALS = (("cpu_pct", "cpu_busy", 90), ("cpu_pressure_pct", "cpu_stall", 10),
           ("memory_pressure_pct", "memory_stall", 10), ("io_pressure_pct", "io_stall", 10))
LABELS = {"cpu_busy": "CPU busy", "cpu_stall": "CPU stalls", "memory_stall": "memory stalls",
          "io_stall": "I/O stalls", "session_limit": "session slots full", "memory": "low spare memory",
          "load": "high load"}


def _current(row, now):
    gate = resources.host_gate(row, now=now)
    at = row.get("at")
    if (gate["state"] not in ("open", "blocked") or not resources._value(at)
            or not 0 <= now - at <= HORIZON):
        return None
    values = resources.public_sample(row)
    return gate["reason_codes"] + [signal for field, signal, floor in SIGNALS if values.get(field, 0) >= floor]


class Window:
    """One local window per receiver. Client polls never count as new probes."""

    def __init__(self):
        self.points = []
        self.policy = None

    def observe(self, row, now):
        current = _current(row, now)
        policy = (row.get("max_load"), row.get("slots"), row.get("reserve_mib"))
        at = row.get("at")
        if (current is None or self.policy != policy or self.points and at < self.points[-1][0]):
            self.points.clear()
        self.policy = policy
        if current is None:
            return None
        self.points[:] = [p for p in self.points if at - p[0] <= HORIZON]
        prior = [p for p in self.points if at - p[0] >= GAP][-2:]
        if not self.points or at - self.points[-1][0] >= GAP:
            self.points.append((at, current))
        else:
            # A clear reading breaks a streak even between two spaced samples.
            last, signals = self.points[-1]
            self.points[-1] = (last, [s for s in signals if s in current])
        return dict(at=at, since=prior[0][0] if prior else at, samples=len(prior) + 1,
                    sustained=[s for s in current if len(prior) == 2 and all(s in p[1] for p in prior)])


def describe(row, window=None, *, now=None):
    """Recompute current signals locally and never repeat arbitrary text from a worker."""
    now = time.time() if now is None else now
    current = _current(row, now)
    if current is None:
        return {}
    at = row["at"]
    result = dict(version=1, at=at, since=at, samples=1, current=current, sustained=[])
    if isinstance(window, dict) and window.get("at") == at:
        since, count = window.get("since"), window.get("samples")
        sustained = window.get("sustained")
        if (resources._value(since) and type(count) is int and 2 <= count <= 3
                and (count - 1) * GAP <= at - since <= HORIZON
                and isinstance(sustained, list) and len(sustained) <= len(LABELS)):
            result.update(since=since, samples=count,
                          sustained=[s for s in current if count == 3 and s in sustained])
    return result


def explain(row, details):
    """Short numeric reasons for operators. Do not infer CPU saturation from load."""
    if not details:
        return []
    lines = []
    for signal in details["current"]:
        if signal == "load":
            detail = f"Load {row['load']:.2f} must be below {row['max_load']:g}"
        elif signal == "session_limit":
            detail = f"{row['occupied']} of {row['slots']} session slots occupied"
        elif signal == "memory":
            detail = f"{row['spare_mib']:g} MiB spare, at least {resources.MIN_MIB} MiB required"
            reserved, pending = row.get("reserve_mib"), row.get("pending_mib")
            if resources._value(reserved) and resources._value(pending):
                detail += f" ({row['available_mib']:g} available, {reserved:g} reserved, {pending:g} newly granted)"
        else:
            field = next(k for k, s, _ in SIGNALS if s == signal)
            detail = f"{LABELS[signal]} {row[field]:g}% (advisory)"
        lines.append(detail + (" across three probes" if signal in details["sustained"] else ""))
    return lines
