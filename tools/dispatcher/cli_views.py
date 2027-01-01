"""Opt-in terminal views of public fleet metadata."""
from __future__ import annotations

from datetime import datetime, timezone

from . import provider_wait
from .resources import public_drains, public_quota, public_sample


_SELECTION = {
    "pinned": "You selected this worker.",
    "only_match": "Only this worker matched the request.",
    "ready": "This worker is ready and the next choice is waiting.",
    "provider": "Provider capacity is available here.",
    "capacity": "The local resource checks passed here.",
    "headroom": "Best resource and provider headroom score.",
    "queue_depth": "Shorter queue than the next choice.",
    "sessions": "Fewer occupied sessions than the next choice.",
    "load": "Lower reported load than the next choice.",
    "name": "Worker name broke a tie.",
}


def _text(value):
    if value is None or value == "":
        return "-"
    # Never interpret terminal controls in remote status or provider messages.
    return "".join(c if c.isprintable() else " " for c in str(value))


def _table(headings, rows):
    cells = [[_text(c) for c in row] for row in [headings, *rows]]
    widths = [max(map(len, column)) for column in zip(*cells)]
    return ["  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in cells]


def _phase(task):
    phase = task.get("phase") or task.get("state")
    return _text(phase) + (" (draining)" if task.get("draining") else "")


def provider_hint(row):
    info = provider_wait.public(row.get("provider_wait"))
    if not info:
        return ""
    detail = provider_wait.CAUSES[info["cause"]]
    if reset := _reset(info.get("reset_at")):
        detail += f" (reported reset {reset} UTC, subject to recheck)"
    if after := info.get("refresh_after"):
        clock = datetime.fromtimestamp(after, timezone.utc).strftime("%H:%M:%S")
        detail += f" (on-demand check available after {clock} UTC)"
    return detail


def _blocker(task):
    reasons = [task["blocker"]] if task.get("blocker") else []
    rejected = task.get("rejected")
    for name, items in (rejected if isinstance(rejected, dict) else {}).items():
        if isinstance(items, list) and items:
            reasons.append(f"{name} ({', '.join(map(str, items))})")
    if hint := provider_hint(task):
        reasons.append(hint)
    return " — ".join(map(_text, reasons))


def _worker(task):
    return task.get("machine") or task.get("target")


def _reset(at):
    if at is not None:
        try:
            return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OverflowError, OSError):
            return None


def _load(reply):
    rows, warnings, quotas, pressure = [], [], [], []
    for name, machine in sorted(reply["machines"].items()):
        state = machine.get("state")
        maintenance = machine.get("maintenance")
        if isinstance(maintenance, dict) and maintenance.get("state") in ("roster_changed", "release_mismatch"):
            warnings.append(f"Warning  {_text(name)}  Local roster or release changed. "
                            "Check service pins before restarting the receiver.")
        if state in ("idle", "busy", "full") and not machine.get("unreachable"):
            slots = f"{_text(machine.get('occupied'))}/{_text(machine.get('slots'))}"
            memory = machine.get("spare_mib")
        else:
            slots = memory = None
        blocker = machine.get("blocker")
        pools = [p for p in machine.get("pools") or [] if isinstance(p, dict)]
        if not blocker and pools and all(p.get("blocker") for p in pools):
            blocker = ", ".join(dict.fromkeys(str(p["blocker"]) for p in pools))
        drains = public_drains(machine, "active") if slots and not machine.get("stale_at") else {}
        rows.append((name, state, slots, machine.get("active"), drains.get("draining"),
                     machine.get("queued"), memory, blocker))
        if drains.get("draining"):
            cancelled = drains["cancelled_draining"]
            completed = drains["draining"] - cancelled
            detail = [f"{_text(p.get('harness'))} {p['draining']}" for p in pools
                      if public_drains(p, "reserved").get("draining")]
            suffix = " (" + ", ".join(detail) + ")" if detail else ""
            warnings.append(f"{_text(name)}  Awaiting exit  {cancelled} cancelled, {completed} completed{suffix}. "
                            "These slots are included in reserved.")
            if cancelled and any(p.get("harness") == "pi" and p.get("cancelled_draining") for p in pools):
                warnings.append(f"{_text(name)}  The Linux worker owner can preview detached Pi reviews "
                                "with rally repair reviews --human.")
        if slots and not machine.get("stale_at"):
            shadow = machine.get("pressure_shadow")
            load, limit = machine.get("load"), machine.get("max_load")
            if (isinstance(shadow, dict) and shadow.get("current") in ("hold", "clear")
                    and shadow.get("sustained") in ("hold", "clear", "unknown")
                    and all(type(v) in (float, int) and 0 <= v < 2**63 for v in (load, limit))):
                host = public_sample(machine)
                pressure.append((name, f"{load:.2f}/{limit:g}", shadow["current"], shadow["sustained"],
                                 host.get("cpu_pressure_pct"), host.get("memory_pressure_pct")))
        for pool in pools:
            if pool.get("registration_warning"):
                warnings.append(f"Warning  {_text(name)}  {_text(pool.get('harness'))}  "
                                + _text(pool["registration_warning"]))
            if slots is None or machine.get("stale_at"):
                continue
            quota = public_quota(pool)
            if "quota_pct" in quota:
                short = f"{quota['five_hour_pct']:g}%" if "five_hour_pct" in quota else None
                weekly = f"{quota['weekly_pct']:g}%" if "weekly_pct" in quota else None
                quotas.append((name, pool.get("harness"), f"{quota['quota_pct']:g}%",
                               _reset(quota.get("quota_resets_at")), short, _reset(quota.get("five_hour_resets_at")),
                               weekly, _reset(quota.get("weekly_resets_at"))))
    headers = ("MACHINE", "STATE", "USED/TOTAL", "RESERVED", "DRAINING", "QUEUED", "SPARE MiB", "BLOCKER")
    lines = _table(headers, rows) + list(dict.fromkeys(warnings))
    if pressure:
        lines.extend(["", "Load gate today and under a proposed sustained-load rule"])
        lines.extend(_table(("MACHINE", "LOAD/LIMIT", "CURRENT", "PROPOSED", "CPU STALL %", "RAM STALL %"), pressure))
    if quotas:
        lines.append("")
        headers = ("MACHINE", "HARNESS", "LOWEST LEFT", "RESET UTC", "5H LEFT", "5H RESET UTC",
                   "WEEKLY LEFT", "WEEKLY RESET UTC")
        if not any(row[4] for row in quotas):
            headers = headers[:4] + headers[6:]
            quotas = [row[:4] + row[6:] for row in quotas]
        lines.extend(_table(headers, quotas))
    return lines


def _listing(reply):
    rows = [(t["id"], _worker(t), t.get("project"), t.get("harness"), _phase(t), _blocker(t))
            for t in reply["tasks"]]
    lines = (_table(("TASK ID", "WORKER", "PROJECT", "HARNESS", "PHASE", "BLOCKER"), rows)
             if rows else ["No tasks in this page." if reply.get("before") else "No matching tasks reported."])
    if reply.get("before"):
        lines.append("Continue with the same filters and --all --before " + _text(reply["before"]))
    return lines


def _settings(settings):
    if not isinstance(settings, dict):
        return ""
    labels = [_text(settings[k]) for k in ("harness", "model", "effort") if settings.get(k)]
    for name in ("fast", "persistent"):
        if type(settings.get(name)) is bool:
            labels.append(name + (" on" if settings[name] else " off"))
    return " · ".join(labels)


def _details(task):
    verification = task.get("verification")
    if not isinstance(verification, dict):
        verification = {}
    values = [
        ("Task", task.get("id")), ("Phase", _phase(task)), ("Worker", _worker(task)),
        ("Source", task.get("source")), ("Session", task.get("session")),
        ("Project", task.get("project")), ("Corrections", task.get("revisions")), ("Moved from", task.get("moved_from")),
        ("Scope", task.get("scope")),
        ("Workflow", task.get("workflow")), ("Attempt", task.get("generation")), ("Memory MiB", task.get("mib")),
        ("Requested", _settings(task)), ("Verified", _settings(verification.get("settings") or {})),
        ("Version", verification.get("version")), ("Confined", verification.get("confined")),
        ("Blocker", _blocker(task)), ("Fallback", task.get("fallback")),
    ]
    if task.get("draining") is True:
        values.append(("Capacity", "Slot held until the worker confirms exit."))
        if (task.get("state") == "cancelled" and task.get("harness") == "pi"
                and task.get("scope") == "read-only"):
            values.append(("Owner", "On the Linux worker, preview with rally repair reviews --task "
                           + _text(task.get("id")) + " --human."))
    codes = task.get("reason_codes")
    if (task.get("state") == "queued" and task.get("generation") == 0 and isinstance(codes, list)
            and ("project_link" in codes or "project_missing" in codes)):
        values.append(("Checkout", "Check the current project name. For a renamed standalone order, "
                                   "the submitting peer can use rally amend TASK_ID --new-project NAME."))
    due = task.get("retry_at")
    if task.get("state") == "queued" and type(due) in (int, float) and 0 < due < 253402300799:
        values.append(("Retry after", datetime.fromtimestamp(due, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")))
    return [f"{label:<11} {_text(value)}" for label, value in values if value is not None and value != ""]


def render(action, reply):
    if action == "preflight" and "workers" in reply:
        rows = [(name, row.get("availability") or ("ready" if row["ready"] else "blocked"),
                 row.get("mib"), ", ".join(filter(None, [*row["reasons"], provider_hint(row)])))
                for name, row in reply["workers"].items()]
        lines = _table(("WORKER", "STATE", "MiB", "REASONS"), rows)
        for name, row in reply["workers"].items():
            if sample := row.get("memory_history"):
                n = sample["completed"] + sample["oom"]
                peak = sample.get("p90_mib")
                note = f"  Successful peak p90 {peak} MiB." if peak else ""
                lines.append(f"{_text(name)}  Matching memory history  {sample['oom']}/{n} out of memory.{note}")
        if reply.get("target"):
            label = "Selected" if reply.get("ready") else "Proposed (waiting)"
            lines.append(label + "  " + _text(reply["target"]) + "  " + _settings(reply))
            if reply.get("selection") in _SELECTION:
                lines.append(_SELECTION[reply["selection"]])
        if not rows:
            lines.append(_text(reply.get("error") or "No workers available"))
    elif "error" in reply:
        lines = ["Error  " + _text(reply["error"])]
        last = reply.get("last_known") or reply.get("task")
        if isinstance(last, dict):
            lines += ["Last known status", *_details(last)]
        if reply.get("fallback"):
            lines.append(_text(reply["fallback"]))
    elif action == "load":
        lines = _load(reply)
    elif action == "list":
        lines = _listing(reply)
    else:
        lines = _details(reply["task"])
    for name, reason in sorted(reply.get("unavailable", {}).items()):
        lines.append(f"Unavailable  {_text(name)} — {_text(reason)}")
    return "\n".join(lines)


def progress(reply):
    if "task" in reply:
        task = reply["task"]
        return " · ".join(filter(None, (_text(_worker(task)), _phase(task), _blocker(task))))
    reasons = [f"{_text(name)} ({_text(reason)})" for name, reason in sorted(reply["unavailable"].items())]
    return "Waiting for status from " + ", ".join(reasons)
