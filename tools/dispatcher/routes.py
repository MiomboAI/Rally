"""Launch adapters shared by workers and historical desk tasks. Only a claimed launch can reach the sidecar recorder."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import time

if __package__.startswith("tools."):
    from ..rally_adapters import SLUG, dispatch_command, settings
else:
    from rally_adapters import SLUG, dispatch_command, settings
from . import checkpoint, currency, desktop, layout, meter, packets, permit, record, scope
from .placement import rank, selected_pool, validate_requires
from .wire import invoke, remote


class Unavailable(ValueError):
    """Bounded, non-private worker explanations suitable for a request receipt."""


def admission_evidence(job, sample):
    """The exact admission receipt an ordered attempt must have produced."""
    return dict(settings=settings(job), scope=job["scope"], input_digest=job.get("input_digest"),
                version=sample["harness_versions"][job["harness"]])


def check_job(job, config=None):
    dispatch_command(job, bool(job.get("resume_id")))
    validate_requires(job)
    required = ["project", "kind", "owner", "purpose", "authorization", "branch"]
    if job["replayable"] or job.get("resume_id"):
        required.append("retry_authorization")
    for field in required:
        value = job.get(field)
        if field == "purpose" and job.get("order_id") and isinstance(value, str) and value.strip():
            continue
        if (not isinstance(value, str) or not value.strip() or value.startswith("-")
                or any(c in value for c in ("\n", "\r", "\0"))):
            raise ValueError("missing or malformed " + field)
    if not SLUG.fullmatch(job["project"]) or not SLUG.fullmatch(job["kind"]):
        raise ValueError("invalid slug")
    if type(job["heavy"]) is not bool or type(job["replayable"]) is not bool:
        raise ValueError("work class and replay policy must be explicit")
    if not isinstance(job["targets"], dict) or not job["targets"]:
        raise ValueError("no known worker project root for requested destination")
    if config is not None and not set(job["targets"]).issubset(config["nodes"]):
        raise ValueError("unknown worker")
    scope.properties(job["mib"])
    for path in job["targets"].values():
        directory = Path(path)
        if (not directory.is_absolute() or ".." in directory.parts or str(directory) != path
                or not path.isprintable() or directory.name.startswith("-")
                or directory.parts[-4:-1] != ("projects", job["project"], "worktrees")):
            raise ValueError("workspace outside the project")
    if job["replayable"]:
        checkpoint.validate(job["files"])
    if job.get("resume_id") and (len(job["targets"]) != 1 or job["replayable"]):
        raise ValueError("native resume is machine-local")
    if job.get("proof") and (job["proof"] is not True or job.get("resume_id")
                             or job["heavy"] or job["replayable"] or len(job["targets"]) != 1):
        raise ValueError("proof requires a disposable light worker")


def vector(value):
    return (isinstance(value, list) and bool(value)
            and all(isinstance(s, str) and s.strip() and s.isprintable() for s in value))


def recorded(config, node):
    path = Path(node.get("launcher") or "")
    return (vector(node.get("helper")) and vector(node.get("launch_helper"))
            and vector(config.get("lane_record")) and path.is_absolute() and path.name in ("rally-run", "fh-run")
            and ".." not in path.parts and "projects" not in path.parts)


class Routes:
    def __init__(self, config):
        self.config = config
        self.releases = currency.Releases(config)
        self.nodes = config["nodes"]
        if not isinstance(self.nodes, dict) or not all(isinstance(node, dict) for node in self.nodes.values()):
            raise ValueError("expected a map of worker declarations")
        for name, node in self.nodes.items():
            layout.validate(node.get("filesystem", {}))
            if "native" in node and (not desktop.enabled(node) or not desktop.pinned(node.get("launcher"))):
                raise ValueError("invalid native worker configuration")
            if "request_route" in node:
                route = node["request_route"]
                if (not desktop.enabled(node) or not isinstance(route, dict)
                        or not vector(route.get("helper")) or not isinstance(route.get("worker"), str)
                        or not Path(route["worker"]).is_absolute() or set(route) - {"helper", "worker", "protocol"}):
                    raise ValueError("invalid desktop mailbox route")
            identity = node.get("worker_name", name)
            if (not identity or identity == config.get("desk_name") or node.get("os") not in ("Linux", "Darwin")
                    or sum(n.get("worker_name", k) == identity for k, n in self.nodes.items()) != 1):
                raise ValueError("expected a distinct request source")

    def request(self, name, op, args=None, **kwargs):
        node = self.nodes[name]
        if op == "exchange" and ("request_route" in node or desktop.existing_user(node.get("native"))):
            # A desktop mailbox remains useful even if the native launcher is unavailable.
            uid = node["native"]["desktop_uid" if "request_route" in node else "worker_uid"]
            reply = remote(node.get("request_route", node), op, dict(args or {}, mailbox_uid=uid), **kwargs)
            if not isinstance(reply, dict) or reply.get("mailbox_uid") != uid:
                raise ValueError("desktop mailbox account unverified")
            return reply
        native = desktop.policy(node)
        desktop.check_operation(node["os"], op, native)
        if op == "prepare" and args.get("native") != native:
            raise ValueError("launch policy changed")
        if native:
            args = dict(args or {}, native=native)
        policy = node.get("filesystem", {})
        if op in ("snapshot", "export", "restore"):
            project = Path(args["workspace"]).parts[-3]
            args = dict(args, mounts=layout.project_mounts(policy.get("mounts", {}), project))
        elif op == "hygiene":
            args = dict(args or {}, filesystem=policy, worker=node.get("worker_name", name),
                        plan=(args or {}).get("plan") is True and node["os"] == "Linux")
        return remote(node, op, args, **kwargs)

    def recorded(self, node):
        return recorded(self.config, node)

    def sample(self, name, *, local=False, inventory=False):
        node = self.nodes[name]
        try:
            identity = node.get("worker_name", name)
            if (not identity or identity == self.config.get("desk_name")
                    or sum(item.get("worker_name", key) == identity for key, item in self.nodes.items()) != 1):
                return {"error": "desk or ambiguous worker identity"}
            request = {"capabilities": node.get("capabilities", {}), "sync": node.get("sync", {})}
            request.update(filesystem=node.get("filesystem", {}), inventory=inventory)
            if desktop.enabled(node):
                request["native_slots"] = node["slots"]
            sample = self.request(name, "probe", request, timeout=60)
            if not isinstance(sample, dict) or sample.get("worker") != identity:
                return {"error": "missing or wrong worker identity"}
            sample.pop("pool", None)
            sample.pop("pools", None)
            self.releases.attach(sample, node)
            if desktop.enabled(node) and not desktop.ready(node, sample):
                return dict(sample, error="native worker verification failed")
            if node["os"] != "Linux" and not desktop.enabled(node):
                # A healthy desktop probe is advisory capacity, not a probe
                # failure: name both facts so operators and conformance can
                # tell "awake, reporting, never launchable" from "asleep or
                # off-network" (the exception path below). The error string
                # stays, because placement excludes on it.
                sample["advisory"] = True
                sample["launcher"] = "none"
                sample["error"] = "advisory only, no supervised launcher"
            elif local:
                sample["pool"] = dict(id=node.get("pool"), at=sample["at"],
                                      verified=True, free=sample["local_free"])
            elif not self.recorded(node):
                sample["error"] = "no recorded launch route"
            else:
                pools, errors, unavailable = {}, [], []
                declared = list(node["pools"].items()) if isinstance(node.get("pools"), dict) else []
                # Older rosters also name their default in the mapped pools.
                # Reading it twice can duplicate a denial or mix account samples.
                if node.get("pool") and node["pool"] not in {v for _, v in declared if isinstance(v, str)}:
                    declared.append((None, node["pool"]))
                for declared_for, pool_id in dict.fromkeys(
                        (key, value) for key, value in declared if isinstance(value, str) and value):
                    failures = len(errors)
                    try:
                        pools[pool_id] = meter.configured(self.config, pool_id, node["ttl"], include_quota=True)
                    except meter.PoolUnavailable as exc:
                        # A capped, exhausted, removed or signed-out pool is unavailable.
                        # Record which orders it blocks; never an error.
                        entry = dict(id=pool_id, reason=exc.reason, **exc.quota)
                        for field in ("harness", "model", "provider", "until", "local_limit"):
                            if getattr(exc, field):
                                entry[field] = getattr(exc, field)
                        if declared_for:
                            entry["declared_for"] = declared_for
                        unavailable.append(entry)
                    except meter.SuspectMeter as exc:
                        errors.append(str(exc))
                    except FileNotFoundError:
                        errors.append("provider meter file missing")
                    except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
                        safe = str(exc) if type(exc) is ValueError and str(exc).startswith((
                            "provider ", "invalid meter", "quota ", "missing measured ", "unknown or expired ",
                            "credential expired", "invalid observation", "ambiguous observation")) else type(exc).__name__
                        errors.append("unverified provider evidence: " + safe)
                    if len(errors) > failures and declared_for:
                        # A failed meter belongs to the declared harness. Preserve
                        # the bounded reason even if a sibling meter is healthy.
                        unavailable.append(dict(id=pool_id, declared_for=declared_for, reason=errors[-1]))
                sample["pools"] = pools
                sample["unavailable_pools"] = unavailable
                if pools:
                    sample["pool"] = next(iter(pools.values()))
                elif errors:
                    # Unverifiable independence between accounts remains a meter
                    # fault. Ordinary mapped failures stay local to their harness.
                    suspect = next((e for e in errors if e.startswith("suspect meter")), None)
                    if suspect or not any(entry.get("declared_for") for entry in unavailable):
                        sample["error"] = suspect or errors[0]
            return sample
        except subprocess.TimeoutExpired:
            # Distinct from advisory-healthy: no evidence arrived at all.
            # Asleep, off-network and a hung helper all look like this;
            # never guess which.
            return {"error": "worker probe timed out: unreachable or asleep, no evidence",
                    "unreachable": True}
        except (OSError, ValueError, KeyError, TypeError, RuntimeError,
                subprocess.SubprocessError) as exc:
            return {"error": "worker probe failed: " + type(exc).__name__,
                    "unreachable": True}

    def probe(self, *, local=False, inventory=False):
        with ThreadPoolExecutor(max_workers=8) as workers:
            def collect(key):
                return self.sample(key, local=local, inventory=inventory)

            return dict(zip(self.nodes, workers.map(collect, self.nodes)))

    def input(self, job, attempt):
        return packets.transfer(self, job, attempt)

    def prepare(self, job, attempt, restored, store):
        """Recheck evidence after any restore and before claiming the external send."""
        history = store.history(attempt["task"])
        check_job(job, self.config)
        name = attempt["machine"]
        node = self.nodes[name]
        sample = self.sample(name)
        now = time.time()
        active = [entry for entry in store.active() if entry["run"] != attempt["run"]]
        eligible, rejected = rank(job, {name: node}, {name: sample}, active, history[:-1], now)
        if not eligible:
            raise Unavailable("admission expired: " + ", ".join(rejected[name]))
        pool = selected_pool(job, node, sample, active, now)
        if pool["id"] != attempt["pool"]:
            raise ValueError("reserved pool changed during preparation")
        # Branch/workspace mismatch must surface before the launch claim,
        # not inside permit.consume after the one-use projection is spent.
        mounts = layout.project_mounts(node.get("filesystem", {}).get("mounts", {}), job["project"])
        extra = {}
        if desktop.enabled(node):
            extra = dict(harness=job["harness"], view=node.get("sync", {}).get(job["harness"]),
                         session=attempt["session"], mib=attempt["mib"], native_slots=node["slots"])
        if desktop.reservation(attempt).get("native") != desktop.policy(node):
            raise ValueError("worker changed after reservation")
        checks = {}
        if job.get("order_id"):
            checks.update(settings=settings(job), version=sample["harness_versions"][job["harness"]])
            if job["scope"] == "worktree":
                checks["scope"] = "worktree"
            if job.get("capture_changes"):
                if node["os"] != "Linux":
                    raise Unavailable("work kind unavailable: private change capture")
                checks["capture_changes"] = True
                if job.get("continuation_head"):
                    checks["continuation_head"] = job["continuation_head"]
                    checks["continuation_dirty"] = job["continuation_dirty"]
            if job.get("base_commit"):
                checks["base_commit"] = job["base_commit"]
            if not job.get("worktree"):
                checks.update(order_id=job["order_id"], repo=job.get("repo"))
        verified = self.request(name, "verify-workspace", dict(
            worker=sample["worker"], workspace=job["targets"][name], branch=job["branch"], mounts=mounts, **checks, **extra))
        if not verified.get("verified") and verified.get("reason"):
            reason = verified["reason"]
            if isinstance(reason, str) and reason.startswith((
                    "ordered ", "persistent is ", "installed harness ", "harness changed", "missing harness",
                    "multiple canonical", "canonical clone missing", "wrong branch", "workspace linked")):
                raise Unavailable(reason)
        if (verified.get("verified") is not True or verified.get("mounts") != mounts
                or verified.get("workspace") != job["targets"][name] or verified.get("branch") != job["branch"]):
            raise ValueError("worker refused workspace verification")
        argv = record.command(node, job, attempt, restored)
        if checks and checks["version"] != desktop.reservation(attempt)["harness_versions"][job["harness"]]:
            raise Unavailable("harness changed since reservation, retrying with fresh evidence")
        if "scope" in checks and verified.get("scope") != checks["scope"]:
            if desktop.enabled(node):
                raise Unavailable("worker did not verify native worktree scope")
            raise Unavailable("worker did not verify private worktree Git state")
        if checks and verified.get("settings") != checks["settings"]:
            raise ValueError("worker did not verify ordered settings")
        if job.get("base_commit") and verified.get("base_commit") != job["base_commit"]:
            raise Unavailable("worker did not verify the project base")
        if verified.get("continuation_head") != job.get("continuation_head"):
            raise Unavailable("worker did not verify the original change")
        if job.get("capture_changes") and verified.get("capture_changes") is not True:
            raise Unavailable("worker did not verify change capture support")
        if job.get("input_digest"):
            self.input(job, attempt)
        expires = min(now + 90, sample["at"] + node["ttl"], pool["at"] + node["ttl"], pool["until"])
        run = attempt["run"]
        request = dict(run=run, worker=sample["worker"], workspace=job["targets"][name], mounts=mounts,
                       branch=job["branch"], harness=job["harness"],
                       digest=permit.digest(argv[1:]), expires=expires)
        if checks:
            request.update(settings=checks["settings"], version=checks["version"], scope=job["scope"],
                           input_digest=job.get("input_digest"), resume_id=job.get("resume_id"))
        if extra:
            request.update(extra, native=desktop.policy(node))
            if "order_id" in checks:
                request.update(order_id=checks["order_id"], repo=checks["repo"])
        return request

    def launch(self, job, attempt, restored, admission, store):
        check_job(job, self.config)
        node = self.nodes[attempt["machine"]]
        if (not desktop.supervised(node) or not self.recorded(node)
                or admission.get("native") != desktop.policy(node)
                or (desktop.enabled(node) and desktop.native_slots(admission) != node["slots"])
                or desktop.reservation(attempt).get("native") != desktop.policy(node)):
            raise ValueError("no supervised route")
        argv = record.command(node, job, attempt, restored)
        projection = self.projection(job, attempt, argv)
        if (admission["digest"] != permit.digest(argv[1:]) or admission["run"] != attempt["run"]
                or not store.publish(attempt, permit.digest(projection), admission)):
            raise ValueError("missing or repeated launch claim")
        if store.current(attempt):
            self.forward(projection, argv, store, attempt)
            if not store.rows("SELECT 1 FROM forwarded WHERE run=?", attempt["run"]):
                raise ValueError("recorder failed to consume the dispatcher projection")

    def projection(self, job, attempt, argv):
        return record.sidecar(self.config, job, attempt, argv)

    def forward(self, projection, argv, store, attempt):
        invoke(projection, timeout=60)


def desk_only(config):
    marker = Path(config["desk_root"]).resolve(strict=True)
    if marker != (Path.home() / "workspace" / "rally").resolve():
        raise ValueError("dispatcher service belongs on the coordinator desk")
    if os.uname().nodename != config["desk_name"] or not Path(config["state"]).resolve().is_relative_to(marker):
        raise ValueError("wrong dispatcher host or state directory")
