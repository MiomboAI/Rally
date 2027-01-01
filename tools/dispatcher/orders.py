"""Turn a task into a durable order. Placement cannot change its execution settings."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import uuid

if __package__.startswith("tools."):
    from ..rally_adapters import ADAPTERS, DEFAULT_HARNESS, MAX_EFFORT, MODEL, SLUG, dispatch_command, validate_modes
else:
    from rally_adapters import ADAPTERS, DEFAULT_HARNESS, MAX_EFFORT, MODEL, SLUG, dispatch_command, validate_modes
from . import mailbox, meter, scope
from .placement import declared_pools, validate_requires
from .rollout import validate_branch

MAX_AGENTS = 256
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,95}")
# Public correlations never confer ownership, change placement or require a
# live parent. The parent may belong to a different, currently offline peer.
LINEAGE = {
    "orchestrator": re.compile(r"[^\W_](?:[\w.'’\-]| (?=\S)){0,63}"),
    "workflow": NAME,
    "parent_task": mailbox.KEY,
}
FIELDS = {*LINEAGE, "task", "project", "kind", "target", "harness", "model", "provider", "effort", "capture_changes", "base_commit",
          "fast", "persistent", "mib", "heavy", "requires", "repo", "worktree", "branch", "resume_id", "agents", "scope", "input_digest", "owner_order", "ultra_authorization"}


def arguments(parser, *, task_required=True):
    parser.add_argument("--task", required=task_required, help="the work to perform")
    for field in ("project", "kind", "harness", "model", "provider", "effort", "repo", "worktree",
                  "branch", "resume-id"):
        parser.add_argument("--" + field)
    parser.add_argument("--target", "--machine", help="require this worker, omit for automatic placement")
    for field in ("fast", "persistent"):
        parser.add_argument("--" + field, action=argparse.BooleanOptionalAction)
    parser.add_argument("--heavy", action=argparse.BooleanOptionalAction,
                        help="require a worker that accepts heavy tasks and use its heavy memory default")
    parser.add_argument("--mib", type=int,
                        help="exact memory limit per agent in MiB (64 to 1048576), overriding worker defaults")
    parser.add_argument("--agents", type=int)
    parser.add_argument("--orchestrator", help="public name of the coordinating agent, up to 64 characters")
    parser.add_argument("--workflow", help="public workflow identifier shared across related orders")
    parser.add_argument("--parent-task", help="public Rally task ID of the parent, on any worker")
    parser.add_argument("--scope", choices=["read-only", "worktree"])
    parser.add_argument("--capture-changes", action="store_true", default=None,
                        help="return a private snapshot of committed changes from one Linux worktree")
    parser.add_argument("--base-commit", help="pin a coding task or read-only review to this exact 40-character Git base")
    parser.add_argument("--owner-order", action="store_true", default=None)
    parser.add_argument("--ultra-authorization")
    parser.add_argument("--requires", action="append", help="require a worker capability, repeat for multiple")


def body(args):
    return {k: v for k, v in args.items() if k in FIELDS and v is not None}


def lineage(data, *, strict=True):
    """Validate submitted labels and omit malformed fields in older stored jobs."""
    labels = {}
    for key, rule in LINEAGE.items():
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, str) and rule.fullmatch(value):
            labels[key] = value
        elif strict:
            raise ValueError("invalid " + key)
    return labels


def compatible_harnesses(order):
    if "harness" in order:
        validate_modes(order)
        return {order["harness"]}
    choices, reasons = set(), []
    for harness in ADAPTERS:
        try:
            validate_modes(dict(order, harness=harness))
        except ValueError as exc:
            reasons.append(str(exc))
        else:
            choices.add(harness)
    if not choices:
        raise ValueError("no adapter supports the ordered settings (" + ", ".join(reasons) + ")")
    return choices


def validate(order):
    if set(order) - FIELDS:
        raise ValueError("unexpected order fields")
    lineage(order)
    task = order.get("task")
    if (not isinstance(task, str) or not task.strip() or len(task.encode()) > 16384
            or any(not c.isprintable() and c not in "\n\r\t" for c in task)):
        raise ValueError("supply a nonempty task of at most 16384 bytes")
    for key, rule in (("project", SLUG), ("kind", SLUG), ("harness", SLUG), ("effort", SLUG),
                      ("model", MODEL), ("provider", MODEL), ("repo", NAME), ("target", NAME),
                      ("worktree", NAME), ("resume_id", NAME)):
        if key in order and (not isinstance(order[key], str) or len(order[key]) > 96
                             or not rule.fullmatch(order[key])):
            raise ValueError("invalid " + key)
    for key in ("fast", "persistent", "heavy"):
        if key in order and type(order[key]) is not bool:
            raise ValueError("expected a boolean for " + key)
    if ("worktree" in order) != ("branch" in order):
        raise ValueError("an existing worktree needs both its name and branch")
    if "branch" in order:
        validate_branch(order["branch"])
    if "resume_id" in order and not {"target", "worktree", "harness", "model"} <= order.keys():
        raise ValueError("resume needs its original target, worktree, branch, harness and model")
    if "mib" in order:
        scope.validate_mib(order["mib"])
    if type(order.get("agents", 1)) is not int or not 1 <= order.get("agents", 1) <= MAX_AGENTS:
        raise ValueError(f"expected 1 to {MAX_AGENTS} agents per submission")
    if order.get("agents", 1) > 1 and ("worktree" in order or "resume_id" in order):
        raise ValueError("each agent needs an isolated workspace")
    if "input_digest" in order and (not isinstance(order["input_digest"], str)
            or not re.fullmatch("[0-9a-f]{64}", order["input_digest"])):
        raise ValueError("invalid input digest")
    if order.get("scope", "worktree") not in ("read-only", "worktree"):
        raise ValueError("scope must be read-only or worktree")
    if "capture_changes" in order:
        if (order.get("capture_changes") is not True or order.get("scope", "worktree") != "worktree"
                or order.get("agents", 1) != 1 or order.get("kind", "coding") != "coding"
                or not order.get("project") or ("worktree" in order and not
                    (order.get("parent_task") and order.get("resume_id") and order.get("persistent")))):
            raise ValueError("capture requires one coding order in a new worktree or its verified continuation")
    if "base_commit" in order:
        if not order.get("capture_changes") and not (order.get("scope") == "read-only"
                and order.get("kind") == "review" and order.get("project") and "worktree" not in order):
            raise ValueError("an exact base requires a coding snapshot or a new read-only review")
        if not isinstance(order["base_commit"], str) or not re.fullmatch("[0-9a-f]{40}", order["base_commit"]):
            raise ValueError("expected a 40-character base commit")
    if order.get("owner_order", True) is not True:
        raise ValueError("direct orders carry their origin automatically")
    if "ultra_authorization" in order:
        value = order["ultra_authorization"]
        if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 512:
            raise ValueError("invalid order attribution")
    validate_requires(order)
    compatible_harnesses(order)


def _configured_mib(value, key):
    try:
        scope.validate_mib(value)
    except ValueError as exc:
        raise ValueError(f"invalid {key} memory limit in configuration") from exc
    return value


def _matching_mib(config, key, order, project):
    """Worker defaults and initiator floors use the same structured rules."""
    policy = config.get(key, {})
    validate_requires(order)
    kind = order.get("kind", "coding")
    if not isinstance(kind, str) or (project is not None and not isinstance(project, str)):
        raise ValueError("invalid kind or project for memory policy")
    matches = {"projects": [project], "kinds": [kind], "capabilities": order.get("requires", [])}
    if not isinstance(policy, dict) or set(policy) - {*matches, "heavy"}:
        raise ValueError(f"{key} accepts projects, kinds, capabilities and heavy")
    limits = []
    if order.get("heavy") and "heavy" in policy:
        limits.append(_configured_mib(policy["heavy"], key + ".heavy"))
    for field, names in matches.items():
        values = policy.get(field, {})
        if not isinstance(values, dict):
            raise ValueError(f"{key}.{field} must map names to MiB")
        limits.extend(_configured_mib(values[name], f"{key}.{field}") for name in names if name in values)
    return max(limits, default=0)


def validate_memory_rules(config, key):
    """Check a private policy in full for diagnostics, independently of dispatch."""
    _matching_mib(config, key, {"heavy": True}, None)
    policy = config.get(key, {})
    for field in ("projects", "kinds", "capabilities"):
        for name, value in policy.get(field, {}).items():
            if field == "capabilities":
                validate_requires(dict(requires=[name]))
            elif not SLUG.fullmatch(name) or len(name) > 96:
                raise ValueError("invalid memory policy label")
            _configured_mib(value, key + "." + field)


def memory_floor_mib(config, order, project=""):
    """An initiator can raise implicit budgets, never override a per-order limit."""
    if "mib" in order or "memory_floor_mib" not in config:
        return 0
    return _matching_mib(config, "memory_floor_mib", order, order.get("project") or project)


def memory_mib(config, order, project):
    """Use the same per-agent worker defaults for placement and durable acceptance."""
    if "mib" in order:
        scope.validate_mib(order["mib"])
        return order["mib"]
    default = _configured_mib(config.get("default_mib", 1024), "default_mib")
    return max(default, _matching_mib(config, "memory_mib", order, project))


def build(config, order, *, source=None, confined=""):
    validate(order)
    if confined and order.get("project", confined) != confined:
        raise ValueError("confined order must stay in its originating project")
    project = order.get("project") or confined or config.get("default_project")
    if not project:
        raise ValueError("project unknown outside a project context, supply --project")
    if not isinstance(project, str) or not SLUG.fullmatch(project) or len(project) > 96:
        raise ValueError("invalid project")
    origin = {"source": source or "coordinator", "target": order.get("target")}
    if source:
        origin["worker"] = config["nodes"][source].get("worker_name", source)
    identity = uuid.uuid4().hex
    job = dict(order, project=project, order_id=identity, request_origin=origin,
               owner=origin["source"], authorization="direct order " + identity,
               branch=order.get("branch", "lane/" + identity), kind=order.get("kind", "coding"),
               heavy=order.get("heavy", False), mib=memory_mib(config, order, project),
               replayable=False, targets={})
    job.update(owner_order=True, scope=order.get("scope", "worktree"))
    scope.properties(job["mib"])
    job["purpose"] = job.pop("task")
    if job.get("resume_id"):
        job["retry_authorization"] = job["authorization"]
    return job


def default_model(models, preferred=()):
    """Provider evidence selects a family. Use its newest known release, even if busy."""
    def family(name):
        return re.sub(r"\d+(?:[.-]\d+)*", "#", name)

    families = {family(name) for name in preferred or models}
    if len(families) != 1:
        raise ValueError("provider must identify its best model across families")
    releases = sorted(name for name in set(models).union(preferred) if family(name) in families)
    return max(releases, key=lambda s: tuple(map(int, re.findall(r"\d+", s))))


def provider_evidence(config, now):
    if config.get("glm_pool") or config.get("login_pool"):
        return meter.login_evidence(config, now, provider_evidence)
    try:
        path = config.get("provider_cache") or config["pool_cache"]
        if path in (config.get("login_cache"), config.get("glm_cache")):
            raise ValueError("built-in observations cannot double as external evidence")
        evidence = json.loads(Path(path).read_text())
        age = now - meter.timestamp(evidence["observed_at"])
        if not 0 <= age <= config.get("provider_ttl", 90):
            raise ValueError("stale provider observation")
        best = evidence.setdefault("best_models", {})
        if not isinstance(best, dict) or any(h not in ADAPTERS or not isinstance(m, str)
                                             or not MODEL.fullmatch(m) for h, m in best.items()):
            raise ValueError("invalid best-model evidence")
        if not isinstance(evidence["pools"], dict) or not all(isinstance(p, dict) for p in evidence["pools"].values()):
            raise ValueError("invalid provider observations")
        return evidence
    except ValueError as exc:
        raise ValueError("invalid or stale provider observation") from exc
    except (OSError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("current provider model evidence unavailable: " + type(exc).__name__) from exc


def unresolved_model(message, job, config, pools, now):
    """Explain a missing default without treating sign-out as positive model evidence."""
    node = config.get("node") or config.get("nodes", {}).get(job.get("target"), {})
    for name in declared_pools(node):
        row = pools.get(name, {})
        builtin = (config.get("dedicated_pool"), config.get("login_pool"), config.get("glm_pool"))
        failed = name in builtin and row.get("status") == "unavailable"
        if ((row.get("auth_state") != "signed_out" and not failed) or not isinstance(row.get("harness"), str)
                or row["harness"] not in compatible_harnesses(job)
                or (job.get("provider") and row.get("provider") != job["provider"])):
            continue
        try:
            meter.configured(config, name, node["ttl"], now)
        except meter.PoolUnavailable as exc:
            if exc.reason == meter.SIGNED_OUT or exc.reason.startswith("active login "):
                return ValueError(f"{row['harness']} {exc.reason}, {message}")
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            if failed and str(exc) == meter.COLLECTOR_UNAVAILABLE:
                return ValueError(f"{row['harness']} {meter.COLLECTOR_UNAVAILABLE}, {message}")
            continue  # Never infer sign-out from stale or conflicting evidence.
    return ValueError(message)


def resolve(job, config, now):
    """Pin once, independently of capacity. Capped and offline pools still count."""
    if job.get("resolved"):
        return job
    selected = dict(job)
    harness = job.get("harness")
    if not harness or not job.get("model") or (harness == "pi" and not job.get("provider")):
        evidence = provider_evidence(config, now)
        best = evidence["best_models"] if not job.get("provider") else {}
        pools = evidence["pools"]
        if job.get("proof"):
            # A deployment exercise measures one worker's own adapters.
            # Never narrow the model evidence for an ordinary order.
            local = declared_pools(config["nodes"][job["target"]])
            pools = {key: pools[key] for key in local if key in pools}
            best = {h: m for h, m in best.items() if any(
                p.get("model_verified") is True and (p.get("harness"), p.get("model")) == (h, m)
                for p in pools.values())}
        rows = [p for p in pools.values() if p.get("model_verified") is True
                and p.get("harness") in ADAPTERS and isinstance(p.get("model"), str)
                and (not job.get("provider") or p.get("provider") == job["provider"])]
        if not harness:
            choices = {p["harness"] for p in rows if not job.get("model") or job["model"] == p["model"]}
            choices.update(h for h, m in best.items() if not job.get("model") or m == job["model"])
            choices.intersection_update(compatible_harnesses(job))
            preferred = config.get("default_harness", DEFAULT_HARNESS)
            if not choices:
                raise unresolved_model("no harness attests the requested model and supports the ordered modes",
                                       job, config, pools, now)
            harness = preferred if preferred in choices else sorted(choices)[0]
        rows = [p for p in rows if p["harness"] == harness]
        if "model" not in selected:
            models = {p["model"] for p in rows}
            if not models and not best.get(harness):
                raise unresolved_model("no current model known for " + harness, job, config, pools, now)
            selected["model"] = default_model(models, [best[harness]] if harness in best else [])
        if harness == "pi" and not selected.get("provider"):
            providers = {p.get("provider") for p in rows if p["model"] == selected["model"]}
            if len(providers) != 1 or not all(providers):
                raise ValueError("cannot determine provider for ordered model")
            selected["provider"] = providers.pop()
    if harness not in ADAPTERS:
        raise ValueError("unsupported interactive harness: " + str(harness))
    selected.update(harness=harness, effort=job.get("effort", MAX_EFFORT[harness]), resolved=True)
    if selected["effort"] == "ultra":
        selected.setdefault("ultra_authorization", selected["authorization"])
    dispatch_command(selected, bool(selected.get("resume_id")))
    return selected


def destinations(job, nodes, samples):
    """Map task identity to worker-local logical paths. Never accept paths from the caller."""
    paths = {}
    for name, node in nodes.items():
        if job.get("target") and name != job["target"]:
            continue
        root = samples.get(name, {}).get("projects_root")
        if not root:
            worker = Path(node.get("worker", ""))
            if "projects" not in worker.parts:
                continue
            root = Path(*worker.parts[:worker.parts.index("projects")+1])
        root = Path(root)
        if root.is_absolute() and root.name == "projects" and ".." not in root.parts:
            leaf = job.get("worktree", "order-" + job["order_id"])
            paths[name] = str(root / job["project"] / "worktrees" / leaf)
    return dict(job, targets=paths)
