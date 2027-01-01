"""Measure an alternative load rule. Admission never consumes this evidence."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import sqlite3

from . import placement, resources, sync

GAP = 15
HORIZON = 120
HISTORY = 256
KINDS = {"coding", "review", "build", "compile", "test"}


def exit_sample(status):
    """Keep only final counters from an independently verified reservation."""
    ended, code = status.get("ended"), status.get("code")
    if not resources._value(ended) or not ended or type(code) is not int or not -255 <= code <= 255:
        return None
    result = dict(ended=ended, code=code)
    peak, events = status.get("peak_bytes"), status.get("memory_events")
    if type(peak) is int and resources._value(peak):
        result["peak_bytes"] = peak
    if isinstance(events, dict):
        killed = events.get("oom_kill")
        if type(killed) is int and resources._value(killed):
            result["memory_events"] = dict(oom_kill=killed)
    return result


class Window:
    """Two prior probes at least 15 seconds apart plus the current one."""
    def __init__(self):
        self.previous = {}

    def observe(self, name, node, sample, now):
        points = self.previous.setdefault(name, [])
        at, load, limit = sample.get("at"), sample.get("load"), node.get("max_load")
        if (sample.get("error") or not placement.number(load) or not placement.number(limit) or not limit
                or not sync.fresh(at, now, node.get("ttl"), desk_local=True) or now - at > HORIZON):
            points.clear()
            return None
        if points and (at < points[-1][0] or limit != points[-1][1]):
            points.clear()
        points[:] = [pt for pt in points if at - pt[0] <= HORIZON]
        prior = [pt for pt in points if at - pt[0] >= GAP][-2:]
        if not points or at - points[-1][0] >= GAP:
            points.append((at, limit, load))
        current = "hold" if load >= limit else "clear"
        sustained = "unknown"
        if len(prior) == 2:
            sustained = "hold" if current == "hold" and all(v >= limit for _, _, v in prior) else "clear"
        return dict(current=current, sustained=sustained, samples=1 + len(prior))


def first_opportunity(row, rejected, samples, now):
    """Record only first grants delayed solely by the existing load threshold."""
    job = row["job"]
    target = job.get("target")
    if row["generation"] or not target:
        return None
    prior = row["why"].get("shadow_at")
    if (placement.number(prior) and row["created"] <= prior <= now
            and row["why"].get("shadow_revision") == job.get("revisions", 0)):
        return prior
    reasons = rejected.get(target, [])
    sample = samples.get(target, {})
    shadow = sample.get("pressure_shadow") or {}
    if (len(reasons) == 1 and reasons[0].startswith("one-minute load ")
            and shadow.get("current") == "hold" and shadow.get("sustained") == "clear"
            and sync.fresh(sample.get("at"), now, HORIZON, desk_local=True)):
        return now


def summarize(db):
    """Use bounded local evidence. Do not retrieve prompts, paths, output or account data."""
    rows = db.execute("""
        SELECT json_extract(t.job,'$.kind'), json_extract(t.job,'$.heavy'), a.mib,
               a.generation, a.started, t.created, a.finished, a.failure,
               json_extract(a.sample,'$.cpu_pressure_pct'), json_extract(a.sample,'$.memory_pressure_pct'),
               json_extract(a.sample,'$.shadow_at'),
               json_extract(coalesce(json_extract(a.evidence,'$.drain_exit'), a.evidence),'$.peak_bytes'),
               json_extract(coalesce(json_extract(a.evidence,'$.drain_exit'), a.evidence),'$.memory_events.oom_kill')
        FROM attempt a JOIN task t ON a.task=t.id ORDER BY a.rowid DESC LIMIT ?""", (HISTORY,))
    groups = defaultdict(list)
    for kind, heavy, mib, gen, started, created, finished, failure, cpu, mem, shadow, peak, oom in rows:
        if not placement.number(mib):
            continue
        key = (kind if isinstance(kind, str) and kind in KINDS else "other", heavy == 1, mib)
        delay = started - created if gen == 1 and started >= created else None
        earlier = started - shadow if placement.number(shadow) and created <= shadow <= started else None
        measured = bool(finished and (placement.number(oom) or failure == "oom"))
        groups[key].append(dict(delay=delay, earlier=earlier, cpu=cpu, memory=mem, peak=peak,
                                measured=measured, killed=measured and (failure == "oom" or bool(oom))))

    def observed(items, field):
        return [r[field] for r in items if resources._value(r[field])]

    for (kind, heavy, mib), items in sorted(groups.items()):
        row = dict(kind=kind, heavy=heavy, mib=mib, attempts=len(items),
                   oom_observed=sum(r["measured"] for r in items), oom=sum(r["killed"] for r in items))
        for field in ("delay", "earlier", "cpu", "memory"):
            values = observed(items, field)
            if values:
                row[field] = dict(n=len(values), mean=round(sum(values) / len(values), 2))
        peaks = observed(items, "peak")
        if peaks:
            row["peak_mib"] = round(max(peaks) / (1024 ** 2), 2)
        yield row


def snapshot(peer):
    path = peer.db
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("unexpected worker database")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        return list(summarize(db))


def _public(row):
    kind = row["kind"]
    if kind not in KINDS | {"other"} or type(row["heavy"]) is not bool:
        raise ValueError("invalid workload")
    result = dict(kind=kind, heavy=row["heavy"])
    for k in ("mib", "attempts", "oom_observed", "oom"):
        if type(row[k]) is not int or not 0 <= row[k] < 2**63:
            raise ValueError("invalid workload count")
        result[k] = row[k]
    if not row["oom"] <= row["oom_observed"] <= row["attempts"] <= HISTORY:
        raise ValueError("invalid outcome count")
    if resources._value(row.get("peak_mib")):
        result["peak_mib"] = row["peak_mib"]
    for k in ("delay", "earlier", "cpu", "memory"):
        if k in row:
            mean, n = row[k]["mean"], row[k]["n"]
            if not resources._value(mean) or type(n) is not int or not 1 <= n <= row["attempts"]:
                raise ValueError("invalid sample mean")
            result[k] = dict(mean=mean, n=n)
    return result


def history(network, target):
    from . import fleet_check, mesh
    machines = {}
    for name, state, reply in fleet_check.gather(network, fleet_check.targets(network, target), pressure=1):
        if not state:
            try:
                groups = reply["workloads"]
                if not isinstance(groups, list) or len(groups) > HISTORY:
                    raise ValueError("invalid workload summary")
                rows = [_public(r) for r in groups]
                if sum(r["attempts"] for r in rows) > HISTORY:
                    raise ValueError("invalid workload count")
                machines[name] = dict(state="measured" if rows else "empty", workloads=rows)
                continue
            except mesh.ERRORS:
                state = "unconfirmed"
        machines[name] = dict(state=state)
    ok = {"measured", "empty", "initiator-only"}
    return dict(machines=machines, ready=all(r["state"] in ok for r in machines.values()))


def render(result):
    from . import cli_views
    rows = []
    for name, row in result["machines"].items():
        if not row.get("workloads"):
            rows.append((name, row["state"], *[None] * 8))
        for r in row.get("workloads", []):
            means = [r.get(k, {}).get("mean") for k in ("delay", "earlier", "cpu", "memory")]
            oom = f"{r['oom']}/{r['oom_observed']}" if r["oom_observed"] else None
            rows.append((name, r["kind"] + (" heavy" if r["heavy"] else ""), r["mib"], r["attempts"],
                         *means, r.get("peak_mib"), oom))
    headings = ("MACHINE", "KIND", "MiB", "RUNS", "WAIT s", "EARLIER s", "CPU STALL %", "RAM STALL %", "PEAK MiB", "OOM")
    return "\n".join([*cli_views._table(headings, rows),
                      "Earlier measures a possible earlier grant under sustained load. Actual admission is unchanged."])
