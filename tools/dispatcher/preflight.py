"""Read-only order assessment. Only placement labels leave the initiating machine."""

from concurrent.futures import ThreadPoolExecutor
import time

from . import collector, glm, mailbox, orders, provider_wait, queue_reasons, resources, scope, workload


SETTINGS = ("harness", "model", "effort", "provider", "fast", "persistent")
RANK = ("ready", "provider", "capacity", "headroom", "queue_depth", "sessions", "load", "name")


class NoPlacement(ValueError):
    """Preserve safe, structured causes when a saved order needs another placement pass."""
    def __init__(self, report):
        super().__init__(report["error"])
        self.reason_codes = sorted({code for row in report["workers"].values() for code in row["reason_codes"]})


def _selection(eligible, target, pinned):
    """Explain the first difference from the next candidate in the actual ranking."""
    if target is None:
        return None
    if pinned:
        return "pinned"
    if len(eligible) == 1:
        return "only_match"
    best = eligible[target]
    second = min(value for name, value in eligible.items() if name != target)
    return next(key for key, a, b in zip(RANK, best, second) if a != b)


def resolve(config, settings, now):
    """Preview a named worker's own defaults using the same evidence as intake."""
    if not isinstance(settings, dict) or settings.keys() - set(SETTINGS):
        return dict(settings_blocker="invalid preview settings")
    try:
        orders.validate(dict(settings, task="preview"))
        selected = orders.resolve(dict(settings, authorization="preview"), config, now)
    except ValueError as exc:
        return dict(settings_blocker=str(exc))
    return dict(order_settings={k: selected[k] for k in SETTINGS if k in selected})


def hint(key, project, order):
    fields = ("project", "repo", "kind", "requires", "heavy", "mib", "capture_changes", "base_commit")
    query = {k: order[k] for k in fields if k in order}
    if glm.requested(order):
        query.update(check_glm=True, check_login=False)
    elif order.get("harness", collector.HARNESS) != collector.HARNESS:
        query["check_login"] = False
    if order.get("worktree"):
        query.update(worktree=order["worktree"], branch=order["branch"])
    return dict(request=key, project=project, body=dict(action="load", placement=True, **query))


def probe(network, query, order, *, target=None):
    """Recheck only a matching provider that expired in transit or is still refreshing."""
    reports = {target: network.query(target, query)} if target else network.gather(query)
    now = time.time()
    harness = glm.HARNESS if glm.requested(order) else order.get("harness", collector.HARNESS)

    def due(row):
        if (row.get("state") not in ("idle", "busy", "full") or row.get("unreachable")
                or row.get("stale_at") or not resources.valid_until(row, "probe_until", now)):
            return False
        reason = row.get("provider_blockers", {}).get(harness, "")
        if "active login refresh pending" in reason:
            return True
        for pool in row.get("pools", []):
            if (pool.get("harness") == harness
                    and (not order.get("provider") or pool.get("provider") == order["provider"])
                    and (not order.get("model") or pool.get("model") == order["model"])
                    and any(not resources.valid_until(pool, k, now) for k in ("quota_until", "valid_until"))):
                return True
        return False

    retry = [name for name, row in reports.items() if due(row)]
    if retry:
        # One bounded follow-up per affected peer. Replace the whole reading
        # so a fresh allowance can never validate an old host or workspace.
        with ThreadPoolExecutor() as pool:
            again = pool.map(lambda name: network.query(name, query), retry)
            reports = {**reports, **dict(zip(retry, again))}
    return reports


def _budget(order, report, floor_mib):
    """Older workers advertise just their default. Never shrink it to the floor."""
    if "mib" in order:
        return order["mib"]
    if report.get("memory_blocker"):
        raise ValueError(report["memory_blocker"])
    worker_mib = report.get("order_mib", report.get("default_mib", 1024))
    scope.validate_mib(worker_mib)
    return max(worker_mib, floor_mib)


def _pool_exclusion(pool):
    """Unlike a busy pool, this pool cannot recover as current tasks finish."""
    if reason := pool.get("capability_blocker") or pool.get("capacity_error"):
        return reason
    if pool.get("worker_share") == 0:
        reason = pool.get("blocker") or ""
        return reason if reason.startswith("worker share is zero") else "worker share is zero"


def assess(load, order, floor_mib=0, *, now=None):
    """Choose the model first, even when all pools offering it are full."""
    now = time.time() if now is None else now
    candidates = {name: row for name, row in load.items() if row.get("state") in ("idle", "busy", "full")}
    compatible = orders.compatible_harnesses(order)
    choices = [(name, pool) for name, row in candidates.items() for pool in row.get("pools", [])
               if pool["harness"] in compatible
               and (not order.get("provider") or pool.get("provider") == order["provider"])
               and (not order.get("model") or pool["model"] == order["model"])]
    harnesses = {p["harness"] for _, p in choices}
    harness = order.get("harness") or (orders.DEFAULT_HARNESS if orders.DEFAULT_HARNESS in harnesses
                                       else min(harnesses, default=None))
    models = {p["model"] for _, p in choices if p["harness"] == harness}
    preferred = {row["best_models"][harness] for row in candidates.values() if harness in row.get("best_models", {})}
    if order.get("provider"):
        preferred.clear()
    model = order.get("model") or (orders.default_model(models, preferred) if preferred or models else None)

    workers, eligible = {}, {}
    for name, row in load.items():
        if name not in candidates:
            if row.get("role") != "initiator-only":
                workers[name] = dict(ready=False, availability="unknown",
                                     reason_codes=["offline" if row.get("unreachable") else "probe"],
                                     reasons=[row.get("reason") or row.get("blocker") or "worker unreachable"])
            continue
        matching = [p for n, p in choices if n == name and (p["harness"], p["model"]) == (harness, model)]
        reasons, waits = [], []
        # An older reply can expire in transit or while other peers answer.
        # Do the same check on a pending outbox retry as on its first send.
        if row.get("unreachable") or row.get("stale_at") or not resources.valid_until(row, "probe_until", now):
            reasons.append("stale or missing probe")
        if (order.get("capture_changes") or order.get("base_commit")) and (
                row.get("coding_version") != 1 or row.get("os") != "Linux"):
            reasons.append("work kind unavailable: private change capture")
        if not row.get("project_available", True):
            reasons.append(row.get("project_blocker") or "project checkout unavailable")
        if row.get("os") == "Darwin" and (order.get("input_digest") or order.get("resume_id")
                or order.get("scope") == "read-only" or order.get("persistent")):
            reasons.append("native worker cannot serve this workspace or mode")
        if order.get("kind", "coding").casefold() in {k.casefold() for k in row.get("deny", [])}:
            reasons.append("work kind unavailable")
        if order.get("heavy") and row.get("light_only") is not False:
            reasons.append("light work only")
        missing = set(order.get("requires", [])) - set(row.get("capabilities", []))
        if missing:
            reasons.append("missing capabilities " + ", ".join(sorted(missing)))
        try:
            memory = _budget(order, row, floor_mib)
        except ValueError as exc:
            memory = None
            reasons.append(str(exc))
        if memory and row.get("max_mib", memory) < memory:
            reasons.append(f"requested {memory} MiB exceeds worker limit of {row['max_mib']} MiB")
        elif memory and row.get("spare_mib", 0) < memory:
            waits.append(f"insufficient memory ({row.get('spare_mib', 0)} MiB spare, {memory} MiB requested)")
        if row["occupied"] >= row["slots"]:
            waits.append(f"session limit ({row['occupied']}/{row['slots']} worker slots occupied)")
        if row.get("settings_blocker"):
            reasons.append(row["settings_blocker"])
        for field in ("blocker", "workspace_blocker"):
            if row.get(field):
                if field == "blocker" and row[field] in row.get("provider_blockers", {}).values():
                    continue
                waits.append(row[field])
        capacity = not waits
        usable = [p for p in matching if not _pool_exclusion(p)]
        current = [p for p in usable if resources.valid_until(p, "valid_until", now)
                   and resources.valid_until(p, "quota_until", now)]
        ready = any(p.get("free", 0) > 0 and not p.get("blocker") for p in current)
        if not matching:
            reasons.append(row.get("provider_blockers", {}).get(harness) or "no pool for the selected harness and model")
        elif not usable:
            reasons.extend(_pool_exclusion(p) for p in matching)
        elif not current:
            reasons.append("provider observation stale")
        elif not ready:
            waits.extend(p.get("blocker") or "no free provider slots" for p in current)
        history = workload.history(row, order, memory, now) if memory else {}
        if not reasons:
            cost = resources.score(row, current, memory, order.get("heavy", False), now=now)
            cost += workload.penalty(history)
            eligible[name] = (not (ready and capacity), not ready, not capacity, cost,
                              row["queued"], row["occupied"], row.get("load") or 0, name)
        diagnostics = list(dict.fromkeys(reasons + waits))
        workers[name] = dict(ready=not reasons and not waits, mib=memory, reasons=diagnostics,
                             **queue_reasons.preview(row, diagnostics))
        if history:
            workers[name]["memory_history"] = history
        if info := provider_wait.details(diagnostics, current, row, harness, now=now):
            workers[name]["provider_wait"] = info
    for worker in workers.values():
        worker["guidance"] = queue_reasons.guidance(worker, now=now)
    target = min(eligible, key=eligible.get) if eligible else None
    report = dict(ready=bool(target and workers[target]["ready"]), target=target,
                  selection=_selection(eligible, target, order.get("target") == target),
                  harness=harness, model=model, workers=workers)
    if not target:
        reasons = [name + ": " + ", ".join(row["reasons"]) for name, row in workers.items()]
        prefix = "no compatible worker" if candidates else "no reachable execution worker"
        report["error"] = prefix + " (" + ", ".join(reasons) + ")"
    return report


def placement(load, order, floor_mib=0):
    report = assess(load, order, floor_mib)
    if "error" in report:
        raise NoPlacement(report)
    result = dict(order, target=report["target"])
    if floor_mib:
        result["mib"] = report["workers"][report["target"]]["mib"]
    for field in ("harness", "model"):
        if report[field]:
            result[field] = report[field]
    return result


def inspect(network, home, key, order, *, evidence=None):
    """No outbox, prompt, packet or reservation for a preview."""
    project = mailbox.local_project(home)
    if project and order.get("project", project) != project:
        raise ValueError("confined order must stay in its originating project")
    query = hint(key, project, order)
    target = order.get("target")
    if target:
        if target not in network.workers:
            raise ValueError("select an enrolled execution worker")
        query["body"]["resolve_settings"] = {k: order[k] for k in SETTINGS if k in order}
    reports = probe(network, query, order, target=target)
    if target:
        order = dict(order, **reports[target].get("order_settings", {}))
    if evidence is not None:
        evidence.update(reports)
    floor = orders.memory_floor_mib(network.config, order, project)
    result = assess(reports, order, floor)
    if target and "order_settings" in reports[target]:
        result.update(reports[target]["order_settings"])
    result["unavailable"] = {n: r["reason"] for n, r in reports.items() if r.get("unreachable")}
    return result
