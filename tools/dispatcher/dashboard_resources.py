"""Allowlisted capacity readings and a bounded history shared by dashboard tabs."""
from __future__ import annotations

from collections import deque
import math

from .resources import QUOTA, public_quota

METRICS = ("cpu_pct", "total_mib", "swap_total_mib", "swap_used_mib",
           "cpu_pressure_pct", "memory_pressure_pct", "io_pressure_pct")
HISTORY = ("load", "cpu_pct", "available_mib", "swap_used_mib", "occupied")
MAX_SAMPLES = 120
MAX_AGE = 3600


def numbers(row, names):
    """Reject out-of-range readings, nested objects and nonnumeric provider metadata."""
    result = {}
    for key in names:
        value = row.get(key)
        maximum = 100 if key.endswith("_pct") else 2**53 - 1
        if type(value) in (int, float) and 0 <= value <= maximum and math.isfinite(value):
            result[key] = value
    return result


def quota(row):
    """Keep internally consistent evidence as of its reading, including dated history."""
    values = numbers(row, QUOTA)
    for prefix in ("quota", "five_hour", "weekly"):
        if row.get(prefix + "_idle") is True and prefix + "_resets_at" not in row:
            values[prefix + "_idle"] = True
    return public_quota(values, now=values.get("quota_at", 0))


class History:
    """Only the active poll contributes. A repeated worker probe counts once."""

    def __init__(self):
        self.samples = {}

    def attach(self, machines, now):
        # Called under the active snapshot lock. Retain gaps across short outages.
        for name in self.samples.keys() - machines.keys():
            del self.samples[name]
        for name, row in machines.items():
            if row.get("state") == "initiator-only":
                self.samples.pop(name, None)
                continue
            history = self.samples.setdefault(name, deque(maxlen=MAX_SAMPLES))
            while history and history[0]["at"] < now - MAX_AGE:
                history.popleft()
            at = numbers(row, ("at",)).get("at")
            if (row.get("state") in ("idle", "busy", "full")
                    and not row.get("stale_at") and not row.get("unreachable")
                    and at and now - MAX_AGE <= at <= now + 120
                    and (not history or at > history[-1]["at"])):
                sample = numbers(row, HISTORY)
                if sample:
                    history.append(dict(at=at, **sample))
            if history:
                row["resource_history"] = list(history)
