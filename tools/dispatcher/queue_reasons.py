"""Project existing placement evidence into a fixed vocabulary for clients.

Worker probes and saved queue records can predate the sender. Translate known
diagnostics here, never in the scheduler. Unknown text conveys no capacity.
"""
from __future__ import annotations

from . import activity, orders, provider_wait
from .workspace import LINK_ONLY


_PREFIXES = {
    "load": ("one-minute load ",),
    "memory": ("insufficient memory (",),
    "session_limit": ("session limit (", "dedicated local limit reached ("),
    "workspace_busy": ("workspace reserved",),
    "project_ambiguous": ("multiple canonical clones",),
    "project_link": (LINK_ONLY,),
    "project_missing": ("canonical clone missing", "project unknown outside a project context"),
    "project_base": ("project base changed", "ordered project base changed"),
    "project_unavailable": ("project checkout unavailable", "worker project root unknown", "no known worker project root",
                            "wrong branch", "workspace linked", "prepared workspace does not match"),
    "model": ("pool cannot serve ordered model", "provider model mismatch", "no harness attests the requested model"),
    "capability": ("missing capabilities ", "capability unknown or unavailable", "harness stale:",
                   "registration ", "missing harness", "installed harness "),
    "settings": ("ordered ", "persistent is ", "no adapter supports", "invalid preview settings",
                 "cannot determine provider for ordered model", "unsupported interactive harness"),
    "unsupported": ("native worker", "work kind ", "light work only", "no supervised launcher",
                    "resume is local only", "not a worker", "target not registered", "no registered worker"),
    "provider_limit": ("pool exhausted", "pool capped", "no free provider slots", "pool slots full",
                       "worker share full"),
    "provider_unknown": ("pool unverified or stale", "pool window expired", "active login ",
                         "provider observation stale", "provider collector could not verify",
                         "invalid or stale provider observation", "current provider model evidence unavailable",
                         "no current model known", "unverified provider evidence", "provider meter file missing",
                         "suspect meter", "pool absent from meter evidence"),
    "provider_unavailable": ("provider signed out", "worker share is zero", "pool removed",
                             "invalid pool share configuration", "pool shares exceed measured capacity"),
    "probe": ("stale or missing probe", "worker probe stale", "worker probe timed out", "initial worker probe pending",
              "session census unknown", "harness version unknown", "memory unknown", "memory limit unavailable"),
    "preparation": ("worker preparation failed", "preparation"),
    "verification": ("worker outcome uncertain", "worker never entered confinement"),
}
_BUSY = {"load", "memory", "session_limit", "provider_limit", "workspace_busy"}
_UNKNOWN = {"provider_unknown", "probe", "unknown"}
_KNOWN = set(_PREFIXES) | {"offline", "memory_limit", "unknown"}
TASK_STATES = ("queued", "held", "failed", "running", "succeeded", "cancelled")

# A client can localize the action enum or use the fixed next-step text.
# These are presentation hints only. No value here grants a launch or edit.
_CORRECTIONS = {
    "project_link": ("sender", "check_project", "Check the current project and repository on the sending device."),
    "project_missing": ("sender", "check_project", "Check the project name and checkout on the selected worker."),
    "project_ambiguous": ("sender", "select_repo", "Select the repository on the original order."),
    "project_base": ("worker_owner", "check_revision", "Check the approved revision on the worker."),
    "project_unavailable": ("worker_owner", "check_checkout", "Check the worker checkout and branch."),
    "memory_limit": ("sender", "check_budget", "Review the memory budget and the worker limit."),
    "settings": ("sender", "check_settings", "Review the ordered settings on the sending device."),
    "unsupported": ("sender", "check_requirements", "Check the task requirements and worker compatibility."),
    "capability": ("worker_owner", "check_capability", "Check required tools and registrations on the worker."),
    "model": ("worker_owner", "check_model", "Check availability of the exact ordered model."),
    "provider_unavailable": ("worker_owner", "check_provider", "Check provider access on the worker."),
}
_WAIT = {
    "load": "Rally will recheck system load.",
    "memory": "Rally will recheck available memory.",
    "session_limit": "Rally will recheck local session slots.",
    "workspace_busy": "Rally will recheck the reserved checkout.",
    "provider_limit": "Rally will recheck provider capacity before starting.",
    "preparation": "Rally will retry preparation for the original order.",
}


def public_codes(codes):
    if not isinstance(codes, list) or len(codes) > 64:
        return ["unknown"]
    return list(dict.fromkeys(c if isinstance(c, str) and c in _KNOWN else "unknown" for c in codes))


def guidance(row, *, now=None):
    """Versioned display state, independent of durable task and eligibility states."""
    def result(state, actor, action, text, reason=None):
        if row.get("owner") and row["owner"] != row.get("source"):
            if reason == "project_link":
                text = "Check the current project and repository with the desk owner."
            elif reason == "settings":
                text = "Review the ordered settings with the desk owner."
        return dict(version=1, state=state, actor=actor, action=action, next=text, reason=reason)

    state = row.get("state")
    signal = activity.public(row, now=now)
    if signal.get("state") == "waiting_for_input":
        return result("needs_action", "sender", "read_question",
                      "The original sender can read and answer the coding question.")
    if signal.get("state") == "result_ready":
        return result("complete" if state == "succeeded" else "running", "sender", "read_result",
                      "A verified result is available to the original sender.")
    if signal.get("state") == "possibly_stalled":
        return result("needs_action", "sender", "inspect_session",
                      "Check the quiet session before taking action. It may still be working.")
    if state == "cancelled":
        return result("cancelled", "none", "none", "The order was cancelled.")
    if state == "succeeded":
        return result("complete", "none", "none", "The task finished.")
    if state in ("failed", "held"):
        return result("failed" if state == "failed" else "needs_action", "sender", "inspect_order",
                      "Inspect the original order before starting any more work.")
    if state == "running":
        if row.get("phase") in ("starting", "verification pending") or row.get("blocker"):
            return result("checking", "rally", "verify_run", "Rally is verifying the original session.", "verification")
        return result("running", "none", "none", "The task is running.")
    codes = public_codes(row.get("reason_codes", []))
    if state is None and row.get("ready") is True and not codes:
        return result("ready", "none", "none", "The worker will check again at launch.")
    for reason, detail in _CORRECTIONS.items():
        if reason in codes:
            return result("needs_action", *detail, reason)
    wait = provider_wait.public(row.get("provider_wait"), now=now)
    if wait.get("cause") in ("missing", "signed_out") and any(c.startswith("provider_") for c in codes):
        reason = next(c for c in codes if c.startswith("provider_"))
        return result("needs_action", *_CORRECTIONS["provider_unavailable"], reason)
    if wait.get("cause") in ("stale", "login_changed", "unverified", "checking") and "provider_limit" in codes:
        return result("checking", "rally", "refresh", "Rally is refreshing the provider reading.", "provider_limit")
    for reason in codes:
        if reason not in _WAIT:
            return result("checking", "rally", "refresh", "Rally is checking the latest worker evidence.", reason)
    if codes:
        return result("waiting", "rally", "recheck", _WAIT[codes[0]], codes[0])
    if state == "queued" and not row.get("blocker"):
        return result("waiting", "rally", "recheck", "Rally will check placement before starting.")
    return result("checking", "rally", "refresh", "Rally is checking the latest worker evidence.", "unknown")


def code(text):
    if not isinstance(text, str):
        return "unknown"
    # Status prefixes pool refusals. A load report can prefix a sign-in
    # diagnostic with the harness whose provider returned it.
    text = text.removeprefix("pool unavailable: ")
    harness, _, detail = text.partition(" ")
    if harness in orders.ADAPTERS:
        text = detail
    if text.startswith("one-minute load unknown"):
        return "probe"
    if text.startswith("requested ") and "MiB exceeds worker limit of" in text:
        return "memory_limit"
    if text.startswith("missing ") and " declared registration" in text:
        return "capability"
    for name, prefixes in _PREFIXES.items():
        if text.startswith(prefixes):
            return name
    return "unknown"


def preview(row, reasons):
    """Classify availability separately from whether the scheduler may queue."""
    def classify(reason):
        # No model mismatch can be inferred if capacity was never measured.
        if reason == "no pool for the selected harness and model":
            return "model" if row.get("pools") else "provider_unknown"
        result = code(reason)
        # Older peers may have only a spare figure. A known missing reading
        # becomes zero spare in snapshots, but does not prove memory pressure.
        if result == "memory" and (row.get("spare_mib") is None or row.get("available_mib", 0) is None):
            return "probe"
        return result

    codes = list(dict.fromkeys(map(classify, reasons)))
    if not codes:
        state = "ready"
    elif any(c not in _BUSY and c not in _UNKNOWN for c in codes):
        state = "incompatible"
    elif any(c in _UNKNOWN for c in codes):
        state = "unknown"
    else:
        state = "busy"
    return dict(availability=state, reason_codes=codes)


def progress(row):
    """Report current blockers for the assigned worker, never stale alternatives."""
    if not isinstance(row, dict):
        return row
    if "activity" in row:
        summary = activity.public(row)
        row = dict(row)
        row.pop("activity")
        if summary:
            row["activity"] = summary
    if row.get("state") not in TASK_STATES:
        return row
    if row["state"] not in ("queued", "held"):
        return dict(row, guidance=guidance(row))
    rejected = row.get("rejected")
    target = row.get("target")
    reasons = rejected.get(target) if isinstance(rejected, dict) and isinstance(target, str) else None
    if row.get("reason_codes"):
        row = dict(row, reason_codes=public_codes(row["reason_codes"]))
    elif isinstance(reasons, list) and reasons:
        row = dict(row, reason_codes=list(dict.fromkeys(map(code, reasons))))
    elif row.get("blocker"):
        row = dict(row, reason_codes=[code(row["blocker"])])
    return dict(row, guidance=guidance(row))
