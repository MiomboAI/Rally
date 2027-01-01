"""Optional host telemetry and placement preferences. No host or provider identities."""
from __future__ import annotations

from contextlib import suppress
import math
from pathlib import Path
import re
import subprocess
import time

from .scope import MIN_MIB


PERCENTAGES = ("cpu_pct", "cpu_pressure_pct", "memory_pressure_pct", "io_pressure_pct")
MEMORY = ("total_mib", "swap_total_mib", "swap_used_mib")
QUOTA = ("quota_pct", "quota_at", "quota_until", "quota_resets_at",
         "five_hour_pct", "five_hour_resets_at", "weekly_pct", "weekly_resets_at")
PROBE_ERRORS = (ValueError, IndexError, KeyError, OSError, OverflowError, subprocess.SubprocessError)


def _value(v):
    return type(v) in (int, float) and 0 <= v < 2**63


def valid_until(row, key, now):
    """Legacy peers omit deadlines. Reject malformed or expired supplied ones."""
    return key not in row or _value(row[key]) and row[key] > now


def host_gate(row, *, now=None):
    """Describe the host alone. No order, checkout or provider is approved here."""
    if row.get("role") == "initiator-only" or row.get("state") == "initiator-only":
        return dict(state="initiator-only", reason_codes=[])
    if row.get("unreachable") or row.get("state") == "offline":
        return dict(state="checking", reason_codes=["offline"])
    now = time.time() if now is None else now
    load, maximum = row.get("load"), row.get("max_load")
    used, slots = row.get("occupied"), row.get("slots")
    spare, available = row.get("spare_mib"), row.get("available_mib")
    if (row.get("state") not in ("idle", "busy", "full") or row.get("stale_at")
            or "probe_until" not in row or not valid_until(row, "probe_until", now)
            or not all(map(_value, (load, maximum, spare, available))) or not maximum or spare > available
            or type(used) is not int or type(slots) is not int or used < 0 or slots <= 0):
        return dict(state="checking", reason_codes=["probe"])
    reasons = []
    if load >= maximum:
        reasons.append("load")
    if used >= slots:
        reasons.append("session_limit")
    if spare < MIN_MIB:
        reasons.append("memory")
    return dict(state="blocked" if reasons else "open", reason_codes=reasons)


def drains(attempts):
    """Count subsets of existing reservations. Never infer exit from a missing session."""
    cancelled = sum(a.get("cancelled") is True for a in attempts)
    completed = sum(a.get("finished") is not None and not a.get("cancelled") for a in attempts)
    return dict(draining=cancelled + completed, cancelled_draining=cancelled)


def public_drains(row, total):
    """Only forward coherent counts, including zero, from peers that report them."""
    held, draining, cancelled = row.get(total), row.get("draining"), row.get("cancelled_draining")
    if (all(type(v) is int for v in (held, draining, cancelled))
            and 0 <= cancelled <= draining <= held < 2**53):
        return dict(draining=draining, cancelled_draining=cancelled)
    return {}


def public_sample(sample):
    """Never forward raw counters or command output from the worker."""
    return {k: sample[k] for k in (*PERCENTAGES, *MEMORY)
            if _value(sample.get(k)) and (k in MEMORY or sample[k] <= 100)}


def expire_quota(values):
    for name in ("quota_pct", "quota_idle", "five_hour_pct", "five_hour_resets_at", "five_hour_idle",
                 "weekly_pct", "weekly_resets_at", "weekly_idle"):
        values.pop(name, None)


def public_quota(pool, *, now=None):
    values = {k: pool[k] for k in QUOTA if _value(pool.get(k))}
    now = time.time() if now is None else now
    until = values.get("quota_until", 0)

    def valid_window(kind):
        reset = kind + "_resets_at"
        if pool.get(kind + "_idle") is True:
            if (values.get(kind + "_pct") == 100 and reset not in pool
                    and until <= values.get("quota_at", 0) + 90):
                values[kind + "_idle"] = True
                return True
            return False
        return values.get(reset, 0) >= until

    if (values.get("quota_pct", math.inf) > 100 or values.get("quota_at", math.inf) > now
            or not now < until or not valid_window("quota")):
        expire_quota(values)
        return values
    for kind in ("five_hour", "weekly"):
        if not values["quota_pct"] <= values.get(kind + "_pct", -1) <= 100 or not valid_window(kind):
            values.pop(kind + "_pct", None)
            values.pop(kind + "_resets_at", None)
    return values


def cpu_ticks():
    """Linux user/nice already include guest time. Waiting for I/O is idle CPU time."""
    with suppress(*PROBE_ERRORS):
        with Path("/proc/stat").open() as stream:
            label, *ticks = stream.readline().split()
        if label == "cpu" and len(ticks) >= 8:
            ts = list(map(int, ticks[:8]))
            return sum(ts), ts[3] + ts[4]


def linux(before):
    data = {}
    after = cpu_ticks()
    if before and after:
        total, idle = after[0] - before[0], after[1] - before[1]
        if total > 0 and 0 <= idle <= total:
            data["cpu_pct"] = round(100 * (total - idle) / total, 2)
    with suppress(*PROBE_ERRORS):
        fields = dict(row.split(":", 1) for row in Path("/proc/meminfo").read_text().splitlines())
        data["total_mib"] = int(fields["MemTotal"].split()[0]) // 1024
        swap = int(fields["SwapTotal"].split()[0])
        free = int(fields["SwapFree"].split()[0])
        if 0 <= free <= swap:
            data.update(swap_total_mib=swap // 1024, swap_used_mib=(swap - free) // 1024)
    for resource in ("cpu", "memory", "io"):
        with suppress(*PROBE_ERRORS):
            psi = Path("/proc/pressure", resource).read_text()
            match = re.search(r"^some\b.*\bavg60=([\d.]+)", psi, re.MULTILINE)
            if match:
                data[resource + "_pressure_pct"] = float(match[1])
    return public_sample(data)


def darwin():
    def read(*args):
        return subprocess.run(args, timeout=3, capture_output=True, text=True, check=True).stdout

    data = {}
    with suppress(*PROBE_ERRORS):
        data["total_mib"] = int(read("/usr/sbin/sysctl", "-n", "hw.memsize")) // (1024 * 1024)
    with suppress(*PROBE_ERRORS):
        swap = read("/usr/sbin/sysctl", "-n", "vm.swapusage")
        for label, amount in re.findall(r"\b(total|used)\s*=\s*([\d.]+)M", swap):
            data["swap_" + label + "_mib"] = int(float(amount))
    with suppress(*PROBE_ERRORS):
        # Discard the first (since-boot) CPU report.
        output = read("/usr/bin/top", "-l", "2", "-s", "1", "-n", "0")
        idle = re.findall(r"^CPU usage:.*?([\d.]+)% idle", output, re.MULTILINE)
        if len(idle) == 2:
            data["cpu_pct"] = round(100 - float(idle[-1]), 2)
    return public_sample(data)


def score(row, pools, memory, heavy=False, *, now=None):
    """Prefer workers with headroom. Never turn optional metrics into hard limits."""
    metrics = public_sample(row)
    now = time.time() if now is None else now
    remaining = [p["quota_pct"] for p in pools if p.get("free") and not p.get("blocker")
                 and "quota_pct" in public_quota(p, now=now)]
    if not metrics and not remaining:
        return 0
    # Center on neutral for older peers. Use ratios so CPU counts and RAM sizes
    # can differ. Heavy orders put extra weight on contention and memory fit.
    host = []
    for key in PERCENTAGES:
        if key in metrics:
            host.append(metrics[key] / 100)
    for demand, supply in ((row.get("load"), row.get("max_load")),
                           (row.get("occupied"), row.get("slots")),
                           (memory, row.get("spare_mib"))):
        if _value(demand) and _value(supply) and supply:
            host.append(min(1, demand / supply))
    cost = sum(host) / len(host) - 0.5 if host else 0
    quota = 0.5 - max(remaining) / 100 if remaining else 0
    return cost * (2 if heavy else 1) + quota
