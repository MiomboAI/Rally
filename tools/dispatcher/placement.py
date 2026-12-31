"""Pure placement. Unknown observations are never spare capacity."""
from __future__ import annotations

import math
import re

if __package__.startswith("tools."):
    from ..rally_adapters import ADAPTERS
else:
    from rally_adapters import ADAPTERS
from . import currency, desktop, resources, sync


def validate_requires(job):
    requires = job.get("requires", [])
    if (not isinstance(requires, list)
            or any(not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", s)
                   for s in requires) or len(set(requires)) != len(requires)):
        raise ValueError("expected a list of distinct capability names")


def check_capabilities(job, node, sample, now):
    reasons = []
    declared, observed = node.get("capabilities", {}), sample.get("capabilities", {})
    harness = job.get("harness")
    required = set(job.get("requires", []))
    if harness:
        required.add(harness)
        if blocker := sync.registration_blocker(harness, node, sample, now):
            reasons.append(blocker)
    for slug in sorted(required):
        if (not isinstance(declared, dict) or not declared.get(slug)
                or (slug == harness and declared[slug] != ADAPTERS.get(harness))
                or not isinstance(observed, dict) or observed.get(slug) is not True
                or not sync.fresh(sample.get("at"), now, node["ttl"])):
            reasons.append("capability unknown or unavailable: " + slug)
    return reasons


def number(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def session_limit(node):
    return node["slots"]


def occupied_sessions(node, sessions, active):
    """Native probes report private run IDs. Linux probes report tmux names."""
    key = "run" if desktop.enabled(node) else "session"
    return set(sessions) | {a[key] for a in active}


def pending_mib(sample, local):
    """Count grants made from this probe, before their use can be measured."""
    at = sample.get("at")
    if at is None:
        return 0
    return sum(a["mib"] for a in local if desktop.reservation(a).get("at") == at)


def load_blocker(load, maximum):
    if not number(load):
        return f"one-minute load unknown (must be below {maximum})"
    if load >= maximum:
        return f"one-minute load {load:g} must be below {maximum}"


def pool_blocker(pool, reserved):
    """A worker's slot allocation is independent of provider quota windows."""
    if pool.get("capacity_error"):
        return pool["capacity_error"]
    if reserved < pool["free"]:
        return None
    if pool.get("active_login"):
        return f"session limit ({reserved}/{pool['local_limit']} worker slots occupied)"
    if "local_limit" in pool and pool.get("harness") == "pi":
        return f"session limit ({reserved}/{pool['local_limit']} local Pi slots occupied)"
    if "local_limit" in pool:
        return f"dedicated local limit reached ({reserved}/{pool['local_limit']} reserved)"
    if "worker_share" in pool:
        share, slots = pool["worker_share"], pool["provider_slots"]
        if not share:
            return f"worker share is zero (0 of {slots} meter slots allocated)"
        return f"worker share full ({reserved}/{share} slots reserved here, {slots} meter slots)"
    if not pool.get("harness"):  # Legacy synthetic placement has no provider meter.
        return "pool exhausted"
    return f"pool slots full ({reserved}/{pool['free']} reserved)"


def declared_pools(node):
    pools = node.get("pools")
    values = list(pools.values()) if isinstance(pools, dict) else []
    if node.get("pool"):
        values.append(node["pool"])
    return list(dict.fromkeys(v for v in values if isinstance(v, str) and v))


def selected_pool(job, node, sample, active=(), now=None):
    """The verified pool that would pay for this job on this node, or None."""
    candidates = []
    pools = sample.get("pools")
    if isinstance(pools, dict):
        candidates.extend(v for v in pools.values() if isinstance(v, dict))
    if isinstance(sample.get("pool"), dict):
        candidates.append(sample["pool"])
    declared = declared_pools(node)
    candidates = [c for c in candidates if c.get("id") in declared]
    if job.get("harness"):
        candidates = [c for c in candidates if c.get("harness") == job["harness"]
                      and c.get("model") == job.get("model")]
    if job.get("provider"):
        candidates = [c for c in candidates if c.get("provider") == job["provider"]]
    if now is not None:
        for candidate in candidates:
            if (candidate.get("verified") is True and type(candidate.get("free")) is int
                    and sum(a["pool"] == candidate["id"] for a in active) < candidate["free"]
                    and sync.fresh(candidate.get("at"), now, node["ttl"], desk_local=bool(job.get("harness")))
                    and (not job.get("harness") or number(candidate.get("until")) and candidate["until"] > now)):
                return candidate
    return candidates[0] if candidates else None


# Capacity facts, not deployment faults. Placement refuses work for these
# exactly as for structural rejections, but conformance reports them as
# honest unavailability instead of failing an otherwise valid order.
# A pool that cannot serve the ordered model and a stale harness are
# capacity facts of the node, never a reason to downgrade the order:
# the ordered model is exact, the lane moves to a node that can serve it
# or parks queued with the reason visible.
AVAILABILITY = ("pool unavailable", "pool exhausted", "pool slots full", "worker share", "pool window expired",
                "dedicated local limit reached",
                "pool cannot serve ordered model", "harness stale")


def availability(reason):
    return isinstance(reason, str) and reason.startswith(AVAILABILITY)


def _current_unavailable(sample, now):
    entries = sample.get("unavailable_pools")
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and ("until" not in entry or number(entry["until"]) and entry["until"] > now):
                yield entry


def _unavailable_pool(job, sample, now):
    """Prefer the ordered provider's own evidence to an unlabelled sibling failure."""
    best, score = None, ()
    for entry in _current_unavailable(sample, now):
        declared = entry.get("declared_for")
        harness = job.get("harness")
        if entry.get("harness") and harness and entry["harness"] != harness:
            continue
        if declared and harness and declared != harness and not declared.startswith(harness + "-"):
            continue
        if entry.get("model") and job.get("model") and entry["model"] != job["model"]:
            continue
        if entry.get("provider") and job.get("provider") and entry["provider"] != job["provider"]:
            continue
        if ("quota_until" in entry and number(entry["quota_until"]) and entry["quota_until"] <= now
                and entry.get("reason") in ("pool capped", "pool exhausted")):
            entry = dict(entry, reason="pool window expired")
        match = (bool(job.get("provider") and entry.get("provider") == job["provider"]),
                 bool(job.get("model") and entry.get("model") == job["model"]),
                 bool(harness and entry.get("harness") == harness), declared == harness)
        if match > score:
            best, score = entry, match
    return best


def _wrong_model_pool(job, node, sample, now):
    """A verified declared pool for this harness attesting a different model.

    Its existence makes the node ineligible for the ordered model; it is
    never evidence the order should be rewritten to the weaker model.
    """
    if not job.get("harness") or not job.get("model"):
        return None
    declared = declared_pools(node)
    pools = sample.get("pools")
    candidates = list(pools.values()) if isinstance(pools, dict) else []
    if isinstance(sample.get("pool"), dict):
        candidates.append(sample["pool"])
    for pool in candidates:
        if (isinstance(pool, dict) and pool.get("id") in declared
                and pool.get("harness") == job["harness"]
                and (not job.get("provider") or job["provider"] == pool.get("provider"))
                and isinstance(pool.get("model"), str) and pool["model"] != job["model"]
                and pool.get("verified") is True
                and sync.fresh(pool.get("at"), now, node["ttl"], desk_local=True)):
            return pool
    for entry in _current_unavailable(sample, now):
        if (entry.get("id") in declared and entry.get("harness") == job["harness"]
                and (not job.get("provider") or job["provider"] == entry.get("provider"))
                and isinstance(entry.get("model"), str) and entry["model"] != job["model"]):
            return entry
    return None


def harness_version_rejection(job, node, sample):
    if job.get("harness"):
        return currency.rejection(job["harness"], node, sample)


def policy_rejections(job, name, node, sample, now):
    """Evaluate configured policy and live evidence independently of current utilization."""
    if not number(node.get("ttl")) or node["ttl"] <= 0:
        return ["invalid probe lifetime"]
    reasons = check_capabilities(job, node, sample, now)
    if node.get("role") != "worker":
        reasons.append("not a worker")
    if name not in job["targets"]:
        reasons.append("outside ordered target" if job.get("target") and name != job["target"]
                       else "worker project root unknown")
    if job["kind"].casefold() in {kind.casefold() for kind in node.get("deny", ())}:
        reasons.append("work kind excluded")
    if job["heavy"] and node.get("light_only") is not False:
        reasons.append("light work only")
    if not number(node.get("max_mib")):
        reasons.append("memory limit unavailable")
    elif job["mib"] > node["max_mib"]:
        reasons.append(f"requested {job['mib']} MiB exceeds worker limit of {node['max_mib']} MiB")
    if desktop.enabled(node):
        if not desktop.ready(node, sample):
            reasons.append("unverified native worker")
        if job.get("scope") == "read-only" or job.get("input_digest"):
            reasons.append("native worker lacks private read-only input support")
        if job.get("persistent"):
            reasons.append("ordered persistence cannot be verified on native desktop")
        if job.get("replayable") or job.get("resume_id") or job.get("proof"):
            reasons.append("native workers require fresh work")
    elif node.get("os") != "Linux":
        reasons.append("no supervised launcher")
    if job.get("harness"):
        if job.get("input_digest") and node.get("protocol") == "run" and not node.get("stream_helper"):
            reasons.append("missing private input stream")
        if job["replayable"] and node.get("protocol") == "run" and not node.get("stream_helper"):
            reasons.append("no private checkpoint stream")
    if sample.get("error"):
        reasons.append(sample["error"])
    if sample.get("os") != node.get("os"):
        reasons.append("platform unknown or changed")
    if not sync.fresh(sample.get("at"), now, node["ttl"]):
        reasons.append("stale or missing probe")
    version_reason = harness_version_rejection(job, node, sample)
    if version_reason:
        reasons.append(version_reason)
    # Provider meters use the desk clock. Synthetic capacity uses the worker probe time.
    pool = selected_pool(job, node, sample, now=now)
    if (not isinstance(pool, dict)
            or pool.get("verified") is not True or type(pool.get("free")) is not int
            or not sync.fresh(pool.get("at"), now, node["ttl"], desk_local=bool(job.get("harness")))):
        wrong = _wrong_model_pool(job, node, sample, now) if pool is None else None
        unavailable = _unavailable_pool(job, sample, now) if pool is None else None
        if wrong and not (unavailable and unavailable.get("model") == job.get("model")):
            reasons.append(f"pool cannot serve ordered model {job['model']} "
                           f"(provider attests {wrong['model']}, no downgrade)")
        elif unavailable:
            reasons.append("pool unavailable: " + str(unavailable.get("reason") or "capped or removed"))
        else:
            reasons.append("pool unverified or stale")
    elif job.get("harness") and (
            pool.get("harness") != job["harness"] or pool.get("model") != job["model"]
            or (job["harness"] == "pi" and (not job.get("provider") or pool.get("provider") != job["provider"]))):
        reasons.append("provider model mismatch")
    elif job.get("harness") and (not number(pool.get("until")) or pool["until"] <= now):
        reasons.append("pool window expired")
    elif (blocker := pool_blocker(pool, 0)) and blocker not in reasons:
        reasons.append(blocker)
    return reasons


def rank(job, nodes, samples, active, history, now):
    """Return ordered candidates and all exclusions, including policy refusals."""
    ranked, excluded = [], {}
    for name, node in nodes.items():
        sample = samples.get(name, {})
        reasons = policy_rejections(job, name, node, sample, now)
        if history and (job.get("resume_id") or not job.get("order_id") and not job["replayable"]) and name != history[0]["machine"]:
            reasons.append("resume is local only")
        if job["replayable"] and any(a["machine"] == name and a["failure"] in ("oom", "lost") for a in history):
            reasons.append("previous worker lost or exhausted")
        if reasons:
            if all(map(availability, reasons)) and (blocker := load_blocker(sample.get("load"), node["max_load"])):
                reasons.append(blocker)
            excluded[name] = reasons
            continue
        local = [a for a in active if a["machine"] == name]
        if job.get("harness") and any(a.get("workspace") == job["targets"][name] for a in local):
            reasons.append("workspace reserved")
        sessions = sample.get("sessions")
        if not isinstance(sessions, list) or not all(isinstance(s, str) for s in sessions):
            reasons.append("session census unknown")
        else:
            occupied = occupied_sessions(node, sessions, local)
            if len(occupied) >= session_limit(node):
                reasons.append(f"session limit ({len(occupied)}/{session_limit(node)} worker slots occupied)")
        available = sample.get("available_mib")
        pending = pending_mib(sample, local)
        if not number(available):
            reasons.append("memory unknown")
        elif available < job["mib"] + node["reserve_mib"] + pending:
            granted = f", {pending} MiB granted since probe" if pending else ""
            reasons.append(f"insufficient memory ({available} MiB available, {job['mib']} MiB requested, "
                           f"{node['reserve_mib']} MiB reserved for the system{granted})")
        load = sample.get("load")
        if blocker := load_blocker(load, node["max_load"]):
            reasons.append(blocker)
        pool = selected_pool(job, node, sample, active, now)
        if pool is None:
            reasons.append("pool unverified or stale")
        elif blocker := pool_blocker(pool, sum(a["pool"] == pool["id"] for a in active)):
            reasons.append(blocker)
        if reasons:
            excluded[name] = reasons
        else:
            host = dict(sample, max_load=node["max_load"], occupied=len(occupied), slots=session_limit(node),
                        spare_mib=available - node["reserve_mib"] - pending)
            cost = resources.score(host, [pool], job["mib"], job["heavy"], now=now)
            ranked.append((cost, load / node["max_load"], len(occupied), pending - available, name))
    return [r[-1] for r in sorted(ranked)], excluded
