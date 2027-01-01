"""A destination is the only writer for its launches. No central service is contacted."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import platform
import sys
import threading
import time
import traceback

from . import (amend, client, collector, currency, desktop, glm, handover, intake, mailbox, mesh, meter, orders,
               packets, preflight, provider_wait, record, queue_reasons, reassignment, rebalance, resource_diagnostics,
               resources, scope, session_probe, setup_cli, shared_work, supervision, sync, wire, workload)
from .engine import Engine
from .routes import Routes
from .placement import check_capabilities, load_blocker, occupied_sessions, pending_mib, pool_blocker, rank, session_limit
from .layout import Layout, project_mounts
from .workspace import LINK_ONLY, base_matches, check_correction, repository
from .store import Store


def checkout_problem(node, order, *, correction=False):
    """Report only the affected selector, never paths or a repository inventory."""
    slug = order.get("project")
    if not isinstance(slug, str) or not slug:
        return "project unknown outside a project context, supply --project"
    try:
        mounts = project_mounts(node.get("filesystem", {}).get("mounts", {}), slug)
        layout = Layout(Path.home(), mounts)
        if order.get("worktree"):
            from . import permit
            layout.directory(slug, "worktrees", order["worktree"])
            path = layout.root / slug / "worktrees" / order["worktree"]
            if order.get("branch"):
                permit.verify_workspace(str(path), order["branch"], mounts)
            else:
                layout.worktree(path)  # Older placement hints omit the branch.
        else:
            checkout = repository(layout, slug, order.get("repo"))
            if order.get("base_commit") and not base_matches(checkout, order["base_commit"]):
                return "project base changed"
            if correction:
                check_correction(layout, slug, order["order_id"], checkout)
    except (OSError, ValueError, TypeError) as exc:
        if str(exc).startswith("wrong branch:"):
            return "wrong branch for requested worktree"
        if str(exc) in ("canonical clone missing", "canonical clone missing for project"):
            return "canonical clone missing for project"
        if str(exc) in (LINK_ONLY, "multiple canonical clones, specify --repo",
                        "prepared workspace does not match the requested repository"):
            return str(exc)
        return "project checkout unavailable"


class LocalRoutes(Routes):
    """Reuse the reservation, guard, permit, worker and sandbox on the receiving host."""
    def __init__(self, config, root, name):
        node = dict(config["node"], worker_name=platform.node())
        super().__init__(dict(config, nodes={name: node}, lane_record=[]))
        self.root, self.name = root, name
        self.launcher = Path(node["launcher"])
        self.worker = self.launcher.parent / "tools/dispatcher/worker.py"
        if not self.recorded(node) or platform.system() != node["os"]:
            raise ValueError("expected the installed pinned launcher for this machine")

    def checkout_problem(self, job):
        return checkout_problem(self.nodes[self.name], job)

    def holds_cancelled(self, attempt):
        """A populated local scope can only keep an existing reservation."""
        if attempt["machine"] != self.name or self.nodes[self.name]["os"] != "Linux":
            return False
        from . import worker
        try:
            # Omit the session argument. A positive cgroup reading needs no
            # tmux census, terminal contents, review output or subprocess.
            status = worker.status(attempt["run"])
            return (status.get("scope_populated") is True and status.get("exec_verified") is True
                    and not status.get("ended") and not status.get("failure"))
        except (AttributeError, *mesh.ERRORS):
            return False

    def recorded(self, node):
        return (desktop.pinned(node["launcher"]) and self.worker.is_file()
                and self.launcher.resolve() in (self.launcher.parent / "tools/rally_run.py",
                                               self.launcher.parent / "tools/fh_run.py")
                and self.worker.resolve() == self.worker and os.access(self.launcher, os.X_OK))

    def request(self, name, op, args=None, *, data=None, timeout=30, **kwargs):
        if name != self.name:
            raise ValueError("placement left the destination")
        node = self.nodes[name]
        native = desktop.policy(node)
        desktop.check_operation(node["os"], op, native)
        args = dict(args or {})
        if native:
            args["native"] = native
        if op == "hygiene":
            args["filesystem"] = node.get("filesystem", {})
        command = [sys.executable, "-I", str(self.worker), op, json.dumps(args, separators=(",", ":"))]
        try:
            return json.loads(wire.invoke(command, data=data, timeout=timeout))
        except RuntimeError as exc:
            # A local process returned a non-zero status for this attempt.
            # Its siblings are still reachable and must be observed.
            if op != "status":
                raise
            raise ValueError("local worker failed to read this attempt") from exc

    def sample(self, name, **kwargs):
        sample = super().sample(name, **kwargs)
        try:
            evidence = orders.provider_evidence(self.config, time.time())
            sample["best_models"] = evidence["best_models"]
        except ValueError:
            pass
        if refresh := getattr(self, "login_refresh", None):
            sample["provider_refresh_after"] = refresh.refresh_after()
        if refresh := getattr(self, "glm_refresh", None):
            refresh.poll()
            sample.setdefault("provider_refresh_after", {}).update(refresh.refresh_after())
        # A shared account has disjoint worker allocations. Nobody borrows
        # another worker's share during a partition.
        for pool in sample.get("pools", {}).values():
            shares = self.config.get("shares", {}).get(pool["id"])
            if shares is not None:
                slots = pool["provider_slots"] = pool["free"]
                if not isinstance(shares, dict) or not all(type(v) is int and v >= 0 for v in shares.values()):
                    sample["error"] = pool["capacity_error"] = "invalid pool share configuration"
                elif sum(shares.values()) > slots:
                    sample["error"] = pool["capacity_error"] = (
                        f"pool shares exceed measured capacity ({sum(shares.values())} allocated, {slots} measured)")
                else:
                    pool["free"] = pool["worker_share"] = shares.get(name, 0)
        for pool in sample.get("unavailable_pools", []):
            shares = self.config.get("shares", {}).get(pool.get("id"))
            if isinstance(shares, dict) and shares.get(name, 0) == 0:
                # A quota reset cannot grant this worker an allocation.
                pool["worker_share"] = 0
        return sample

    def input(self, job, attempt):
        data = json.loads((self.root / "inputs" / job["input_digest"]).read_bytes())
        encoded = json.dumps(data, separators=(",", ":")).encode()
        return packets.install(attempt["run"], job["input_digest"], encoded)

    def projection(self, job, attempt, argv):
        return ["launch", attempt["run"], *argv]

    def forward(self, projection, argv, store, attempt):
        run = record.guard(self.config, store, projection, self)
        if run != attempt["run"] or projection[2:] != argv:
            raise ValueError("recorder mismatch")
        # The durable task, attempt, consumed projection and worker permit
        # are committed before invoking the single pinned launcher.
        wire.invoke(argv, timeout=60)


def launcher_revision(node):
    launcher = node.get("launcher")
    return Path(launcher).parent.name if desktop.pinned(launcher) else None


def snapshot(store, name, report, node, default_mib=1024):
    sample = report.get("samples", {}).get(name, {})
    sessions = sample.get("sessions")
    active = store.active()
    used = len(occupied_sessions(node, sessions or [], active))
    pending = pending_mib(sample, active)
    slots = session_limit(node)
    now = store.clock()
    fresh = sync.fresh(sample.get("at"), now, node["ttl"])
    state = ("unknown" if not isinstance(sessions, list) or not fresh else "full" if used >= slots
             else "busy" if used or store.queue() else "idle")
    blocker = sample.get("error")
    if isinstance(blocker, str) and blocker.startswith("worker probe timed out"):
        blocker = "worker probe timed out, receiver reachable but capacity unknown"
    if not blocker and not fresh:
        blocker = "worker probe stale or not yet complete"
    elif not blocker:
        blocker = load_blocker(sample.get("load"), node["max_load"])
    pools = []
    for p in sample.get("pools", {}).values():
        reservations = [a for a in active if a["pool"] == p["id"]]
        reserved = len(reservations)
        capacity = pool_blocker(p, reserved)
        quota = resources.public_quota(p, now=now)
        if not sync.fresh(p.get("at"), now, node["ttl"], desk_local=True):
            capacity = "provider observation stale"
            resources.expire_quota(quota)
        elif p.get("until", 0) <= now or ("quota_until" in p and p["quota_until"] <= now):
            capacity = "pool window expired"
            resources.expire_quota(quota)
        free = 0 if capacity else p["free"] - reserved
        if p.get("active_login"):
            # This limit belongs to the host. Sessions from other pools use it too.
            free = min(free, max(0, slots - used)) if state != "unknown" else 0
            if not capacity and used >= slots:
                capacity = f"session limit ({used}/{slots} worker slots occupied)"
        pools.append(dict(harness=p["harness"], model=p["model"], provider=p.get("provider"),
                          provider_slots=p.get("provider_slots", p["free"]), reserved=reserved,
                          worker_share=p.get("worker_share"), free=free, **resources.drains(reservations),
                          capacity_error=p.get("capacity_error"), valid_until=p.get("until"),
                          blocker=currency.rejection(p["harness"], node, sample) or capacity, **quota))
        if "local_limit" in p:
            pools[-1]["local_limit"] = p["local_limit"]
    provider_blockers = {}
    for p in sample.get("unavailable_pools", []):
        reason = p["reason"]
        if reason in ("pool capped", "pool exhausted") and "quota_until" in p and p["quota_until"] <= now:
            reason = "pool window expired"
        if (reason == meter.SIGNED_OUT or reason.startswith("active login ")) and p.get("harness") in orders.ADAPTERS:
            harness = p["harness"]
            if not fresh or store.clock() >= p.get("until", 0):
                reason = "provider observation stale"
            update = currency.rejection(harness, node, sample)
            reason = f"{harness} {reason}" + (f", {update}" if update else "")
            provider_blockers[harness] = reason
        if not (p.get("harness") and p.get("model")) and p.get("declared_for"):
            declared = p["declared_for"]
            for adapter in orders.ADAPTERS:
                if declared == adapter or declared.startswith(adapter + "-"):
                    provider_blockers.setdefault(adapter, reason)
                    break
        if p.get("harness") and p.get("model"):
            pools.append(dict(harness=p["harness"], model=p["model"], provider=p.get("provider"),
                              free=0, blocker=reason, worker_share=p.get("worker_share"),
                              **resources.public_quota(p, now=now)))
            if type(p.get("local_limit")) is int and 0 < p["local_limit"] <= slots:
                pools[-1].update(local_limit=p["local_limit"], provider_slots=None)
            if p.get("id"):
                reserved_here = [a for a in active if a["pool"] == p["id"]]
                pools[-1].update(reserved=len(reserved_here), **resources.drains(reserved_here))
    for pool in pools:
        warning = sync.registration_warning(pool["harness"], node, sample, now)
        if warning:
            pool["registration_warning"] = warning
        reasons = check_capabilities({"harness": pool["harness"]}, node, sample, now)
        if reasons:
            pool.update(free=0, capability_blocker=reasons[0], blocker=reasons[0])
    if not blocker and not pools and len(provider_blockers) == 1:
        # Keep the human load summary for single-provider workers. Placement
        # consults the requested harness, even on an all-unavailable worker.
        blocker = next(iter(provider_blockers.values()))
    row = dict(machine=name, at=sample.get("at"), state=state, occupied=used, slots=slots,
                maintenance=report.get("maintenance", {}),
                launcher_revision=launcher_revision(node),
                probe_until=sample["at"] + node["ttl"] if fresh else None,
                pressure_shadow=sample.get("pressure_shadow") if fresh else None,
                active=len(active), queued=len(store.queue()), load=sample.get("load"),
                cpus=sample.get("cpus"), max_load=node["max_load"], reserve_mib=node["reserve_mib"],
                available_mib=sample.get("available_mib"), pools=pools, blocker=blocker,
                provider_blockers=provider_blockers,
                provider_refresh_after=sample.get("provider_refresh_after", {}) if fresh else {},
                pending_mib=pending,
                spare_mib=max(0, (sample.get("available_mib") or 0) - node["reserve_mib"] - pending),
                default_mib=default_mib, light_only=node.get("light_only") is not False,
                os=node["os"], max_mib=node["max_mib"], deny=node.get("deny", []),
                capabilities=sorted(k for k, v in sample.get("capabilities", {}).items()
                                    if v is True and node.get("capabilities", {}).get(k)),
                best_models=sample.get("best_models", {}) if fresh else {},
                current=sample.get("harness_versions", {}), latest=sample.get("harness_latest", {}),
                updates=report.get("harness_updates", {}).get(name, {}),
                **resources.drains(active), **resources.public_sample(sample))
    if details := resource_diagnostics.describe(row, report.get("resource_window"), now=now):
        row["diagnostics"] = details
    return dict(row, host_gate=resources.host_gate(row, now=now))


class Destination:
    def __init__(self, config, name, root, routes):
        if name not in config.get("workers", config["members"]) or not routes:
            raise ValueError("an initiator-only peer cannot own a worker store")
        self.config, self.name, self.root = config, name, root
        self.receiver_revision = setup_cli.version()
        pin = launcher_revision(config.get("node", {}))
        if pin and pin != self.receiver_revision:
            print(f"Rally receiver {self.receiver_revision} differs from launcher {pin}. "
                  "Check node.launcher and the receiver upgrade steps in docs/peers.md.",
                  file=sys.stderr, flush=True)
        self.db = root / "peer.sqlite"
        # Initialize WAL and the schema before any concurrent requests.
        Store(self.db).db.close()
        self.routes = routes
        self.wake = threading.Event()
        self.inputs = threading.Lock()
        self.inventory_lock = threading.Lock()
        self.report = {}
        self.observations = {}
        self.login_refresh = self.glm_refresh = None
        self.roster_path = None
        self.intake_config = dict(config, nodes={k: {} for k in config["members"]})

    def stream(self, source, request, sock):
        """A terminal is ephemeral. Never route input through the order store."""
        from . import terminal, terminal_stream, terminal_wire as frames

        try:
            if (source not in self.config["members"] or source not in self.config.get("terminal_hosts", [])
                    or request.get("target") != self.name or request.get("stream") != "terminal-v1"):
                raise terminal.Unavailable("Worker has not enabled this dashboard for live terminals.")
            if (request.keys() != {"stream", "request", "target", "body", "size"}
                    or not isinstance(request["request"], str) or not mailbox.KEY.fullmatch(request["request"])):
                raise terminal.Unavailable("Invalid terminal request.")
            body = request["body"]
            if not isinstance(body, dict) or body.keys() != {"task", "generation"}:
                raise terminal.Unavailable("Expected a single task and generation.")
            terminal.validate(dict(body, action="terminal"))
            cols, rows = frames.dimensions(request["size"])
            frames.send(sock, dict(destination=self.name, request=request["request"]))
            store = Store(self.db)
            with closing(store.db):
                terminal_stream.serve(store, body["task"], body["generation"], cols, rows, sock)
        except terminal.Unavailable as exc:
            frames.send(sock, dict(error=str(exc)))
        except (EOFError, OSError):
            return
        except mesh.ERRORS:
            frames.send(sock, dict(error="The worker could not keep the terminal attached."))

    def assess(self, store, job, report=None):
        """Use the same local evidence and admission checks before committing the queue row."""
        node = self.config["node"]
        samples = (self.report if report is None else report).get("samples", {})
        reasons = []
        if self.name in samples:
            nodes = {self.name: node}
            job = orders.destinations(job, nodes, samples)
            _, excluded = rank(job, nodes, samples, store.active(), [], store.clock())
            reasons.extend(excluded.get(self.name, []))
        else:
            reasons.append("initial worker probe pending")
        if problem := checkout_problem(node, job):
            reasons.append(problem)
        if reasons:
            checked = store.clock()
            return dict(blocker=", ".join(reasons), rejected={self.name: reasons},
                        reason_codes=list(dict.fromkeys(map(queue_reasons.code, reasons))),
                        checked_at=checked, blocked_since=checked,
                        fallback="retrying placement on the selected worker each cycle",
                        **provider_wait.queued(job, samples.get(self.name, {}), reasons, checked))
        return {}

    def accept(self, source, request):
        if source not in self.config["members"]:
            return dict(error="unknown fleet machine")
        key, body = request["request"], request["body"]
        if not mailbox.KEY.fullmatch(key) or not isinstance(body, dict):
            return dict(error="invalid request")
        if request.get("target") != self.name:
            return dict(error="wrong destination")
        project = request.get("project", "")
        if not isinstance(project, str) or project and not mailbox.SLUG.fullmatch(project):
            return dict(error="invalid project context")
        if body.get("action") in ("inventory", "inventory-change"):
            from . import inventory_service
            return inventory_service.respond(self, source, key, body, project)
        store = Store(self.db)
        with closing(store.db):
            action = body.get("action")
            if action == "inbox":
                from . import inbox
                try:
                    result = inbox.page(store, self.config, source, project, body, self.observations)
                except ValueError:
                    result = dict(error="invalid inbox query")
                return dict(result, request=key, destination=self.name)
            if action == "handoff":
                try:
                    result = handover.apply(store, self.config, source, project, key, body)
                except ValueError as exc:
                    result = dict(error=str(exc))
                return dict(result, request=key, destination=self.name)
            if action == "work" or "work_id" in body and action in ("submit", "adopt"):
                try:
                    members = self.config["members"]
                    worker = shared_work.destination(body.get("work_id"), members, self.config.get("workers", members))
                    if worker != self.name or action == "adopt" or request.get("automatic"):
                        raise ValueError("work ID requires direct delivery to its selected worker")
                    if action == "work":
                        if body.keys() != {"action", "work_id"}:
                            raise ValueError("invalid shared work lookup")
                        result = intake.work(store, body["work_id"], self.observations)
                        return dict(result, request=key, destination=self.name)
                except ValueError as exc:
                    return dict(error=str(exc), request=key, destination=self.name)
            if action in ("changes", "answer", "revise"):
                from . import coding
                result = coding.respond(store, self.name, source, project, body, self.config.get("node"),
                                        config=self.config)
                if result.get("accepted") is True:
                    from . import feedback
                    # Publish only after the acceptance has committed. A lost
                    # response replays the same file on this attempt.
                    run = store.rows("SELECT run FROM attempt WHERE task=? AND generation=?",
                                     result["task"], result["generation"])[0]["run"]
                    try:
                        feedback.deliver(store, run, result["revision"])
                    except coding.ERRORS:
                        result["pending"] = True
                return dict(result, request=key, destination=self.name)
            if action == "terminal":
                from . import terminal
                envelope = dict(request=key, destination=self.name)
                if project or source not in self.config.get("terminal_hosts", []):
                    return dict(envelope, terminal_error="worker has not enabled this dashboard for live terminals")
                try:
                    return dict(envelope, terminal=terminal.exchange(store, body))
                except terminal.Unavailable as exc:
                    return dict(envelope, terminal_error=str(exc))
            if action == "load":
                node = self.config["node"]
                report = self.report
                if self.login_refresh and body.get("placement") and body.get("check_login", True):
                    report = self.login_refresh.snapshot(report, self.name)
                if self.glm_refresh and body.get("placement") and body.get("check_glm") is True:
                    report = self.glm_refresh.snapshot(report, self.name, timeout=4)
                result = snapshot(store, self.name, report, node, self.config.get("default_mib", 1024))
                result["receiver_revision"] = self.receiver_revision
                result["desk_version"] = 1
                if self.config.get("node", {}).get("os") == "Linux" and (
                        not result.get("launcher_revision") or result["launcher_revision"] == self.receiver_revision):
                    result["coding_version"] = 1
                result["can_reassign"] = True
                result["terminal_stream"] = (source in self.config.get("terminal_hosts", [])
                                             and desktop.supervised(node))
                # Automatic placement can consider local availability without
                # sharing a repository inventory, path or prompt with other peers.
                slug = body.get("project") or project or self.config.get("default_project")
                if body.get("placement"):
                    if "resolve_settings" in body:
                        result.update(preflight.resolve(self.config, body["resolve_settings"], store.clock()))
                    try:
                        result["order_mib"] = orders.memory_mib(self.config, body, slug)
                        result.update(workload.observe(store.db, body, result["order_mib"], store.clock()))
                    except ValueError as exc:
                        result["memory_blocker"] = str(exc)
                if body.get("placement") or body.get("project"):
                    problem = checkout_problem(node, dict(body, project=slug))
                    result["project_available"] = problem is None
                    if problem:
                        result["project_blocker"] = problem
                    elif body.get("worktree"):
                        path = Path.home() / "projects" / slug / "worktrees" / body["worktree"]
                        if any(a.get("workspace") == str(path) for a in store.active()):
                            result["workspace_blocker"] = "workspace reserved"
                return result
            if action == "confirm-release":
                confirmed = reassignment.confirm(store, source, project, key, body)
                return dict(request=key, destination=self.name, confirmed=confirmed)
            if action == "release":
                successor = body.get("successor")
                if (body.keys() != {"action", "successor"} or not isinstance(successor, str)
                        or successor == self.name or successor not in self.config.get("workers", self.config["members"])):
                    return dict(error="invalid successor")
                result = reassignment.release(store, source, project, key, successor, config=self.config)
                return dict(result, request=key, destination=self.name)
            if action == "amend":
                try:
                    result = amend.apply(store, self.intake_config, source, project, key, body,
                                         lambda job: checkout_problem(self.config["node"], job, correction=True))
                except ValueError as exc:
                    result = dict(error=str(exc))
                else:
                    self.wake.set()
                return dict(result, request=key, destination=self.name)
            transfer = None
            if action == "adopt":
                transfer = request.get("transfer")
                if not reassignment.valid(transfer, body, self.config.get("workers", self.config["members"])):
                    return dict(error="invalid transfer")
                body = dict(body, action="submit")
                if not reassignment.approved(self.config, store, source, project, key, body, transfer):
                    return dict(request=key, destination=self.name, pending=True, blocker="unconfirmed release")
            if action in ("adopt", "submit"):
                if (body.get("capture_changes") or body.get("base_commit")) and self.config.get("node", {}).get("os") != "Linux":
                    return dict(request=key, destination=self.name, error="work kind unavailable: private change capture")
                if body.get("target") != self.name:
                    return dict(error="order target mismatch")
                if body.get("input_digest"):
                    encoded = json.dumps(request["bundle"], separators=(",", ":")).encode()
                    if packets.digest(encoded) != body["input_digest"]:
                        return dict(error="input checksum mismatch")
                    packets.unpack(encoded)
                    directory = self.root / "inputs"
                    directory.mkdir(mode=0o700, exist_ok=True)
                    path = directory / body["input_digest"]
                    with self.inputs:
                        if not path.exists():
                            scope.atomic(path, request["bundle"])
            report = self.report
            if (action in ("submit", "adopt") and self.login_refresh
                    and body.get("harness", collector.HARNESS) == collector.HARNESS and not glm.requested(body)):
                report = self.login_refresh.snapshot(report, self.name)
            if action in ("submit", "adopt") and self.glm_refresh and glm.requested(body):
                report = self.glm_refresh.snapshot(report, self.name, timeout=4)
            item = dict(body=body, at=store.clock())
            result = intake.respond(store, self.intake_config, source, project, key, item,
                                    observations=self.observations,
                                    check=lambda job: self.assess(store, job, report),
                                    automatic=transfer is not None or request.get("automatic") is True, transfer=transfer)
            if action in ("submit", "adopt") and "id" in result:
                self.wake.set()
            return dict(result, request=key, destination=self.name)

    def run(self):
        from . import bundled_skill
        store = Store(self.db)
        with closing(store.db):
            engine = Engine(store, self.routes, self.root)
            window = resource_diagnostics.Window()
            next_check, maintenance = 0, {}
            while True:
                self.wake.clear()
                try:
                    if self.roster_path and time.monotonic() >= next_check:
                        next_check = time.monotonic() + 60
                        maintenance = bundled_skill.maintain(Path.home(), self.roster_path,
                                                              self.config, self.receiver_revision)
                    report = dict(engine.cycle(), maintenance=maintenance)
                    try:
                        # Observe after grants, once per cycle even when no client is connected.
                        row = snapshot(store, self.name, report, self.config["node"])
                        report["resource_window"] = window.observe(row, store.clock())
                    except session_probe.ERRORS:
                        window = resource_diagnostics.Window()
                    try:
                        node = self.config["node"]
                        self.observations = session_probe.observe(store, self.name, node["os"],
                                                                  self.observations, node["ttl"])
                    except session_probe.ERRORS:
                        self.observations = {}
                    self.report = report
                    scope.atomic(self.root / "latest.json", self.report)
                except Exception:
                    traceback.print_exc()
                    self.observations = {}
                    self.report = {"samples": {self.name: dict(error="worker cycle failed, see local service log")}}
                self.wake.wait(self.config.get("interval", 15))


def deliver(config):
    """Retry the local sender's unresolved orders independently of execution."""
    while True:
        try:
            home = Path.home()
            for key in client.pending(home) + rebalance.watched(home):
                try:
                    reply = client.send(mesh.Mesh(config, timeout=5), home, key, None)
                    if not reply.get("movable") or reply.get("pending"):
                        print(json.dumps(reply), file=sys.stderr, flush=True)
                except (AttributeError, *mesh.ERRORS) as exc:
                    print(json.dumps(dict(request=key, blocker=str(exc)[:200])), file=sys.stderr, flush=True)
        except mesh.ERRORS:
            traceback.print_exc()
        time.sleep(config.get("interval", 15))


def serve(config, root, *, config_path=None):
    os.umask(0o077)
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    if root.resolve() != root or root.stat().st_mode & 0o077 or root.stat().st_uid != os.geteuid():
        raise ValueError("expected private local state")
    with supervision.exclusive(root):
        if config_path is not None and mesh.registry(config_path) != config:
            raise ValueError("Roster changed while starting the receiver. Restart with the current pins.")
        if not config.get("node"):
            # CLI-only peers may optionally keep their outbox retrying. They
            # never bind a port, run admission or create an execution store.
            return deliver(config)
        network = mesh.Mesh(config)
        if network.name not in network.workers:
            raise ValueError("initiator-only peer has conflicting worker settings in node")
        from . import bundled_skill
        bundled_skill.reconcile(Path.home(), config["node"])
        peer = Destination(config, network.name, root, LocalRoutes(config, root, network.name))
        peer.roster_path = config_path
        with network.listen(peer.accept, stream=peer.stream) as listener:
            if config.get("recover_login") is True:
                peer.login_refresh = collector.DemandRefresh(config, config_path, peer.wake)
                peer.routes.login_refresh = peer.login_refresh
                threading.Thread(target=collector.recover, args=(config, config_path), daemon=True).start()
            if config.get("glm_pool"):
                peer.glm_refresh = glm.DemandRefresh(config, config_path, peer.wake)
                peer.routes.glm_refresh = peer.glm_refresh
            threading.Thread(target=peer.run, daemon=True).start()
            threading.Thread(target=deliver, args=(config,), daemon=True).start()
            listener.serve_forever()
