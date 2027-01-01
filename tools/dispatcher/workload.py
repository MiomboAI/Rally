"""Advisory memory history for a single workload class, never an admission grant."""
from __future__ import annotations

import json
import sqlite3

from . import pressure, resources, scope


MAX_AGE = 30 * 86400
MIN_SAMPLES = 5
FRESH = 120


def observe(db, order, mib, now):
    """Read a bounded slice of local counters. Never retrieve prompts or output."""
    kind, heavy = order.get("kind", "coding"), order.get("heavy", False)
    if not isinstance(kind, str) or kind not in pressure.KINDS or type(heavy) is not bool:
        return {}
    try:
        rows = db.execute("""
            SELECT a.run, a.failure, json_extract(a.evidence,
                      '$.run', '$.admitted', '$.entered', '$.unit', '$.cgroup', '$.limits'),
                   CASE WHEN json_type(a.evidence, '$.drain_exit') IS NULL
                        THEN json_extract(a.evidence, '$.ended', '$.code', '$.peak_bytes', '$.memory_events.oom_kill')
                        ELSE json_extract(a.evidence, '$.drain_exit.ended', '$.drain_exit.code',
                                          '$.drain_exit.peak_bytes', '$.drain_exit.memory_events.oom_kill') END
              FROM (SELECT task, run, failure, finished, mib, evidence, sample
                      FROM attempt ORDER BY rowid DESC LIMIT ?) a JOIN task t ON a.task=t.id
             WHERE a.finished BETWEEN ? AND ? AND a.mib=? AND json_extract(t.job,'$.kind')=?
               AND coalesce(json_extract(t.job,'$.heavy'),0)=?
               AND (a.failure='oom' OR (a.failure IS NULL AND t.state='succeeded'))
               AND t.state NOT IN ('cancelled','moved')
               AND coalesce(json_extract(a.sample,'$.os'),'Linux')='Linux'
               AND NOT EXISTS (SELECT 1 FROM draining d WHERE d.run=a.run)
             """, (pressure.HISTORY, now - MAX_AGE, now, mib, kind, heavy))
        kills, peaks = 0, []
        for run, failure, proof, counters in rows:
            try:
                fields = ("run", "admitted", "entered", "unit", "cgroup", "limits")
                if not scope.matches(dict(zip(fields, json.loads(proof), strict=True)), run, mib):
                    continue
                ended, code, peak, oom = json.loads(counters)
            except (TypeError, ValueError, RecursionError):
                continue
            if (not resources._value(ended) or not now - MAX_AGE <= ended <= now + 15 or not ended
                    or type(code) is not int or not -255 <= code <= 255
                    or type(oom) is not int or not resources._value(oom)
                    or type(peak) is not int or not resources._value(peak) or not peak):
                continue
            if failure == "oom" or oom:
                kills += 1
            elif code == 0 and peak <= mib * scope.MIB:
                peaks.append((peak + scope.MIB - 1) // scope.MIB)
    except sqlite3.Error:
        return {}  # Historical samples are optional, including on older stores.
    if len(peaks) + kills < MIN_SAMPLES:
        return {}
    result = dict(kind=kind, heavy=heavy, mib=mib, observed_at=now, completed=len(peaks), oom=kills)
    if len(peaks) >= MIN_SAMPLES:
        result["p90_mib"] = sorted(peaks)[(9 * len(peaks) - 1) // 10]
    return {"memory_history": result}


def history(row, order, mib, now):
    """Validate the exact class, budget and observation before using a peer hint."""
    sample = row.get("memory_history")
    if not isinstance(sample, dict) or row.get("stale_at") or row.get("unreachable"):
        return {}
    kind, heavy = order.get("kind", "coding"), order.get("heavy", False)
    at, completed, oom = (sample.get(k) for k in ("observed_at", "completed", "oom"))
    if (not isinstance(kind, str) or kind not in pressure.KINDS or sample.get("kind") != kind
            or type(heavy) is not bool or sample.get("heavy") is not heavy
            or type(sample.get("mib")) is not int or sample["mib"] != mib
            or not resources._value(at) or not 0 <= now - at <= FRESH
            or not resources.valid_until(row, "probe_until", now)
            or type(completed) is not int or type(oom) is not int or min(completed, oom) < 0
            or not MIN_SAMPLES <= completed + oom <= pressure.HISTORY):
        return {}
    result = dict(kind=kind, heavy=heavy, mib=mib, observed_at=at, completed=completed, oom=oom)
    if completed >= MIN_SAMPLES:
        peak = sample.get("p90_mib")
        if type(peak) is not int or not 0 < peak <= mib:
            return {}
        result["p90_mib"] = peak
    return result


def penalty(sample):
    """Repeated exhaustion can break a close tie. Never shrink a reservation."""
    if not sample or sample["oom"] < 2:
        return 0
    return min(0.25, sample["oom"] / (sample["completed"] + sample["oom"]))
