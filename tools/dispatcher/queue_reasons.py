"""Project existing placement evidence into a fixed vocabulary for clients.

Worker probes and saved queue records can predate the sender. Translate known
diagnostics here, never in the scheduler. Unknown text conveys no capacity.
"""
from __future__ import annotations

from . import orders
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
    "project_unavailable": ("project checkout unavailable", "worker project root unknown",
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
    if not isinstance(row, dict) or row.get("state") not in ("queued", "held"):
        return row
    rejected = row.get("rejected")
    target = row.get("target")
    reasons = rejected.get(target) if isinstance(rejected, dict) and isinstance(target, str) else None
    if isinstance(reasons, list) and reasons:
        return dict(row, reason_codes=list(dict.fromkeys(map(code, reasons))))
    if row.get("blocker"):
        return dict(row, reason_codes=[code(row["blocker"])])
    return row
