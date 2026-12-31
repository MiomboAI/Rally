"""Advisory batch placement. This module has no submission, reservation or retry path."""
from __future__ import annotations

from contextlib import nullcontext
import json
import os
import stat
import sys
import time
import uuid

from . import cli_views, orders, packing, placement, preflight, resources, sync

FIELDS = {"project", "repo", "worktree", "branch", "target", "kind", "requires", "heavy", "mib",
          "scope", "capture_changes", "base_commit", *preflight.SETTINGS}
LIMIT = 128 * 1024


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate plan key")
    return result


def read(path):
    if str(path) == "-":
        stream = nullcontext(sys.stdin.buffer)
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        stream = os.fdopen(fd, "rb")
    with stream as source:
        if str(path) != "-" and not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("expected a regular workload file")
        data = source.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("workload exceeds 128 KiB")
    return json.loads(data, object_pairs_hook=_unique)


def validate(data, workers):
    if (not isinstance(data, dict) or set(data) != {"version", "jobs"} or type(data["version"]) is not int
            or data["version"] != 1 or not isinstance(data["jobs"], list) or not 1 <= len(data["jobs"]) <= 32):
        raise ValueError("expected a version 1 plan with 1 to 32 jobs")
    jobs = {}
    for row in data["jobs"]:
        if (not isinstance(row, dict) or not {"id", "project"} <= row.keys() <= FIELDS | {"id"}
                or not isinstance(row["id"], str) or not orders.NAME.fullmatch(row["id"]) or row["id"] in jobs):
            raise ValueError("use unique job IDs, a project and resource labels only")
        order = {k: row[k] for k in row if k != "id"}
        orders.validate(dict(order, task="preview"))
        if "target" in order and order["target"] not in workers:
            raise ValueError("select an enrolled execution worker")
        jobs[row["id"]] = order
    return jobs


def _capacity(samples, order, report, now):
    """Intersect independent observations. Never add overlapping pool counts or percentages."""
    slots, memory, capacity = [], [], []
    for row in samples:
        if (row.get("state") not in ("idle", "busy") or row.get("unreachable") or row.get("stale_at")
                or not sync.fresh(row.get("at"), now, 90)
                or "probe_until" in row and not _valid(row["probe_until"], now)
                or any(type(row.get(k)) is not int or row[k] < 0 for k in ("slots", "occupied", "spare_mib"))
                or not placement.number(row.get("max_load"))
                or placement.load_blocker(row.get("load"), row["max_load"])
                or row.get("blocker") and row["blocker"] not in row.get("provider_blockers", {}).values()):
            return None
        slots.append(max(0, row["slots"] - row["occupied"]))
        memory.append(row["spare_mib"])
        pools = [p for p in row.get("pools", []) if p.get("harness") == report["harness"]
                 and p.get("model") == report["model"] and not preflight._pool_exclusion(p)]
        selected = order.get("provider") or report.get("provider")
        if selected:
            pools = [p for p in pools if p.get("provider") == selected]
        elif report["harness"] == "pi" and len({p.get("provider") for p in pools}) != 1:
            return None  # The receiver would need a provider selection.
        free = [p["free"] for p in pools if type(p.get("free")) is int and p["free"] > 0 and not p.get("blocker")
                and all(_valid(p[k], now) for k in ("valid_until", "quota_until") if k in p)]
        if not free:
            return None
        capacity.append(max(free))
    return min(slots), min(memory), min(capacity)


def _valid(deadline, now):
    return placement.number(deadline) and deadline > now


def compare(previews, *, now=None, **budget):
    """Build one binary variable for each ready (job, worker) pair."""
    now = time.time() if now is None else now
    choices, limits, penalties, output, samples = {}, {}, {}, {}, {}
    # Identical job shapes share one live report. Avoid rechecking that
    # report once per job, while intersecting every distinct observation.
    for reports in {id(rows): rows for _, _, rows in previews.values()}.values():
        for name, row in reports.items():
            samples.setdefault(name, []).append(row)

    def constrain(needs, key, amount, capacity):
        limits[key] = min(limits.get(key, capacity), capacity)
        needs.append((key, amount))

    for job, (order, report, evidence) in previews.items():
        options, blocked = [], {}
        for name, result in report["workers"].items():
            if order.get("target", name) != name:
                continue
            if any(k in order and k in report and order[k] != report[k] for k in preflight.SETTINGS):
                blocked[name] = ["settings"]
                continue
            if not result["ready"]:
                blocked[name] = result["reason_codes"]
                continue
            available = _capacity(samples[name], order, report, now)
            if not available:
                blocked[name] = ["inconsistent_or_expired"]
                continue
            slots, memory, free = available
            mib, row = result["mib"], evidence[name]
            lane = report["harness"], report["model"]
            needs = []
            constrain(needs, ("session_limit", name), 1, slots)
            constrain(needs, ("memory", name), mib, memory)
            # A provider label is not proof of independent capacity. Use the
            # most conservative matching limit across all jobs on this model.
            constrain(needs, ("provider_limit", name, *lane), 1, free)
            if "worktree" in order:
                constrain(needs, ("workspace_busy", order["project"], order["worktree"]), 1, 1)
            penalties["session_limit", name] = 10000 // max(1, slots)
            pools = [p for p in row["pools"] if (p["harness"], p["model"]) == lane
                     and (not order.get("provider") or p.get("provider") == order["provider"])]
            score = resources.score(row, pools, mib, order.get("heavy", False), now=now)
            cost = round(10000 * score)
            rank = (score, row["queued"], row["occupied"], row["load"], name)
            options.append((rank, packing.Option(name, cost, tuple(needs))))
        choices[job] = [option for _, option in sorted(options, key=lambda pair: pair[0])]
        output[job] = dict(preflight=report["target"], harness=report["harness"], model=report["model"],
                           blocked=blocked, worker=None)
    chosen, stats = packing.solve(choices, limits, penalties=penalties, **budget)
    used = dict.fromkeys(limits, 0)
    for job, option in chosen.items():
        for k, n in option.needs:
            used[k] += n
        output[job].update(worker=option.machine, mib=previews[job][1]["workers"][option.machine]["mib"])
    for job, options in choices.items():
        if job not in chosen:
            for option in options:
                output[job]["blocked"][option.machine] = [k[0] for k, n in option.needs if used[k] + n > limits[k]]
    return dict(advisory=True, reserved=False, ready=len(chosen) == len(choices), jobs=output, solver=stats)


def inspect(network, home, data):
    jobs = validate(data, network.workers)
    cache, previews = {}, {}
    for job, order in jobs.items():
        signature = json.dumps(order, sort_keys=True)
        if signature not in cache:
            evidence = {}
            report = preflight.inspect(network, home, uuid.uuid4().hex, order, evidence=evidence)
            cache[signature] = report, evidence
        previews[job] = (order, *cache[signature])
    return compare(previews)


def render(result):
    rows = []
    solver = result["solver"]
    for job, info in result["jobs"].items():
        reason = "" if info["worker"] else ", ".join(sorted({c for codes in info["blocked"].values() for c in codes}))
        rows.append((job, info["worker"], info.get("mib"), solver["greedy"].get(job), reason))
    heading = f"Advisory only. Fits {solver['count']} of {len(rows)} jobs. Greedy fits {solver['greedy_count']}."
    status = "Optimal for this snapshot." if solver["optimal"] else "Search limit reached. Best feasible plan shown."
    return "\n".join([heading, *cli_views._table(("JOB", "PROPOSED", "MiB", "GREEDY", "WAIT"), rows),
                      status, "No work was submitted or reserved."])


def run(network, home, path, human):
    result = inspect(network, home, read(path))
    print(render(result) if human else json.dumps(result, indent=2))
    return int(not result["ready"])
