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

from . import (client, currency, desktop, intake, mailbox, mesh, meter, orders, packets, record,
               scope, setup_cli, supervision, sync, wire)
from .engine import Engine
from .routes import Routes
from .placement import check_capabilities, load_blocker, occupied_sessions, pending_mib, pool_blocker, rank, session_limit
from .layout import Layout, project_mounts
from .workspace import repository
from .store import Store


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

    def recorded(self, node):
        return (desktop.pinned(node["launcher"]) and self.worker.is_file()
                and self.launcher.resolve() == self.launcher.parent / "tools/fh_run.py"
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
    if not blocker and not fresh:
        blocker = "worker probe stale or not yet complete"
    elif not blocker:
        blocker = load_blocker(sample.get("load"), node["max_load"])
    pools = []
    for p in sample.get("pools", {}).values():
        reserved = sum(a["pool"] == p["id"] for a in active)
        capacity = pool_blocker(p, reserved)
        pools.append(dict(harness=p["harness"], model=p["model"], provider=p.get("provider"),
                          provider_slots=p.get("provider_slots", p["free"]), reserved=reserved,
                          worker_share=p.get("worker_share"), free=0 if capacity else p["free"] - reserved,
                          capacity_error=p.get("capacity_error"),
                          blocker=currency.rejection(p["harness"], node, sample) or capacity))
        if "local_limit" in p:
            pools[-1]["local_limit"] = p["local_limit"]
    provider_blockers = {}
    for p in sample.get("unavailable_pools", []):
        reason = p["reason"]
        if reason == meter.SIGNED_OUT and p.get("harness") in orders.ADAPTERS:
            harness = p["harness"]
            if not fresh or store.clock() >= p.get("until", 0):
                reason = "provider observation stale"
            update = currency.rejection(harness, node, sample)
            reason = f"{harness} {reason}" + (f", {update}" if update else "")
            provider_blockers[harness] = reason
        if p.get("harness") and p.get("model"):
            pools.append(dict(harness=p["harness"], model=p["model"], provider=p.get("provider"),
                              free=0, blocker=reason, worker_share=p.get("worker_share")))
    for pool in pools:
        reasons = check_capabilities({"harness": pool["harness"]}, node, sample, now)
        if reasons:
            pool.update(free=0, capability_blocker=reasons[0], blocker=reasons[0])
    if not blocker and not sample.get("pools") and provider_blockers:
        blocker = ", ".join(provider_blockers.values())
    return dict(machine=name, at=sample.get("at"), state=state, occupied=used, slots=slots,
                launcher_revision=launcher_revision(node),
                active=len(active), queued=len(store.queue()), load=sample.get("load"),
                cpus=sample.get("cpus"), max_load=node["max_load"], reserve_mib=node["reserve_mib"],
                available_mib=sample.get("available_mib"), pools=pools, blocker=blocker,
                provider_blockers=provider_blockers,
                pending_mib=pending,
                spare_mib=max(0, (sample.get("available_mib") or 0) - node["reserve_mib"] - pending),
                default_mib=default_mib, light_only=node.get("light_only") is not False,
                os=node["os"], max_mib=node["max_mib"], deny=node.get("deny", []),
                capabilities=sorted(k for k, v in sample.get("capabilities", {}).items()
                                    if v is True and node.get("capabilities", {}).get(k)),
                best_models=sample.get("best_models", {}) if fresh else {},
                current=sample.get("harness_versions", {}), latest=sample.get("harness_latest", {}),
                updates=report.get("harness_updates", {}).get(name, {}))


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
                result = snapshot(store, self.name, self.report, node, self.config.get("default_mib", 1024))
                result["receiver_revision"] = self.receiver_revision
                result["terminal_stream"] = (source in self.config.get("terminal_hosts", [])
                                             and desktop.supervised(node))
                # Automatic placement can consider local availability without
                # sharing a repository inventory, path or prompt with other peers.
                slug = body.get("project") or project or self.config.get("default_project")
                if body.get("placement"):
                    try:
                        result["order_mib"] = orders.memory_mib(self.config, body, slug)
                    except ValueError as exc:
                        result["memory_blocker"] = str(exc)
                if isinstance(slug, str) and slug and (body.get("placement") or body.get("project")):
                    try:
                        mounts = project_mounts(node.get("filesystem", {}).get("mounts", {}), slug)
                        repository(Layout(Path.home(), mounts), slug, body.get("repo"))
                    except (OSError, ValueError):
                        result["project_available"] = False
                    else:
                        result["project_available"] = True
                return result
            if action == "submit":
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
            item = dict(body=body, at=store.clock())
            result = intake.respond(store, self.intake_config, source, request.get("project", ""), key, item)
            if action == "submit" and "id" in result:
                self.wake.set()
                samples = self.report.get("samples", {})
                if result["state"] == "queued" and not result.get("blocker"):
                    nodes = {self.name: self.config["node"]}
                    job = orders.destinations(store.get(result["id"])["job"], nodes, samples)
                    if self.name in samples:
                        _, rejected = rank(job, nodes, samples, store.active(), [], store.clock())
                        if rejected:
                            result.update(blocker=", ".join(rejected[self.name]), rejected=rejected,
                                          fallback="retrying placement on the selected worker each cycle")
                    else:
                        result.update(blocker="initial worker probe pending", fallback="probing worker now")
            return dict(result, request=key, destination=self.name)

    def run(self):
        store = Store(self.db)
        with closing(store.db):
            engine = Engine(store, self.routes, self.root)
            while True:
                self.wake.clear()
                try:
                    self.report = engine.cycle()
                    scope.atomic(self.root / "latest.json", self.report)
                except Exception:
                    traceback.print_exc()
                    self.report = {"samples": {self.name: dict(error="worker cycle failed, see local service log")}}
                self.wake.wait(self.config.get("interval", 15))


def deliver(config):
    """Retry the local sender's unresolved orders independently of execution."""
    while True:
        try:
            home = Path.home()
            for key in client.pending(home):
                try:
                    reply = client.send(mesh.Mesh(config, timeout=5), home, key, None)
                    print(json.dumps(reply), file=sys.stderr, flush=True)
                except mesh.ERRORS as exc:
                    print(json.dumps(dict(request=key, blocker=str(exc)[:200])), file=sys.stderr, flush=True)
        except mesh.ERRORS:
            traceback.print_exc()
        time.sleep(config.get("interval", 15))


def serve(config, root):
    os.umask(0o077)
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    if root.resolve() != root or root.stat().st_mode & 0o077 or root.stat().st_uid != os.geteuid():
        raise ValueError("expected private local state")
    with supervision.exclusive(root):
        if not config.get("node"):
            # CLI-only peers may optionally keep their outbox retrying. They
            # never bind a port, run admission or create an execution store.
            return deliver(config)
        network = mesh.Mesh(config)
        if network.name not in network.workers:
            raise ValueError("initiator-only peer has conflicting worker settings in node")
        peer = Destination(config, network.name, root, LocalRoutes(config, root, network.name))
        with network.listen(peer.accept, stream=peer.stream) as listener:
            threading.Thread(target=peer.run, daemon=True).start()
            threading.Thread(target=deliver, args=(config,), daemon=True).start()
            listener.serve_forever()
