"""Rally fleet dashboard over loopback and private Tailscale HTTPS."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import ipaddress
import json
from pathlib import Path
import socket
import threading
import time
import uuid

from . import (client, dashboard_activity, dashboard_dispatch, dashboard_inventory, dashboard_live, dashboard_resources,
               dashboard_serve, dashboard_terminal, mailbox, mesh, provider_wait, queue_reasons, resource_diagnostics, resources, terminal)


WEB = Path(__file__).with_name("web")
ASSETS = {"/": ("index.html", "text/html"), "/styles.css": ("styles.css", "text/css"),
          "/terminal.js": ("terminal.js", "text/javascript"), "/app.js": ("app.js", "text/javascript")}
ASSETS.update({
    "/dispatch.js": ("dispatch.js", "text/javascript"),
    "/dispatch.css": ("dispatch.css", "text/css"),
    "/resources.js": ("resources.js", "text/javascript"),
    "/resources.css": ("resources.css", "text/css"),
    "/inventory.js": ("inventory.js", "text/javascript"),
    "/inventory.css": ("inventory.css", "text/css"),
    "/terminal.css": ("terminal.css", "text/css"),
    "/ghostty-web.js": ("vendor/ghostty-web.js", "text/javascript"),
    "/ghostty-vt.wasm": ("vendor/ghostty-vt.wasm.b64", "application/wasm"),
    "/ghostty-LICENSE": ("vendor/ghostty-LICENSE", "text/plain"),
    **{f"/{name}.svg": (f"{name}.svg", "image/svg+xml") for name in
       ("rally", "rally-dark", "rally-wordmark", "rally-wordmark-dark")},
})
HARNESS_LABELS = {"codex": "Codex", "claude-code": "Claude Code", "claude": "Claude Code",
                  "agy": "Antigravity", "antigravity": "Antigravity", "kimi": "Kimi",
                  "kimi-code": "Kimi Code", "pi": "Pi"}
TASK_FIELDS = """id group member project kind machine target source owner work_id orchestrator workflow parent_task
    state phase created started finished generation scope mib harness model effort fast persistent
    draining blocker fallback blocked_since checked_at retry_at revisions moved_from""".split()
MACHINE_FIELDS = """machine state role at active queued slots occupied os load available_mib spare_mib pending_mib default_mib
    unreachable blocker reason terminal_stream launcher_revision receiver_revision cpus max_load max_mib reserve_mib
    light_only""".split()


def fields(row, names):
    """Allowlist scalars. Never serialize a whole peer reply, task or launch record."""
    if not isinstance(row, dict):
        return {}
    return {k: row[k] for k in names if k in row and isinstance(row[k], (str, bool, int, float))}


def public_task(row):
    row = queue_reasons.progress(row)
    task = fields(row, TASK_FIELDS)
    if row.get("activity") and row.get("state") in queue_reasons.TASK_STATES:
        task["activity"] = row["activity"]
    if handoff := fields(row.get("handoff"), ("sender", "recipient", "state", "expires_at", "resolved_at")):
        task["handoff"] = handoff
    if task.get("state") in queue_reasons.TASK_STATES:
        task["guidance"] = row["guidance"]
        if row.get("reason_codes"):
            task["reason_codes"] = queue_reasons.public_codes(row["reason_codes"])
        if task["state"] == "queued" and (wait := provider_wait.public(row.get("provider_wait"))):
            task["provider_wait"] = wait
    if type(row.get("automatic")) is bool:
        task["automatic"] = row["automatic"]
    reasons = row.get("rejected")
    if isinstance(reasons, dict):
        task["rejected"] = {name: [r for r in items if isinstance(r, str)]
                            for name, items in reasons.items() if isinstance(items, list)}
    evidence = row.get("verification")
    if isinstance(evidence, dict):
        observed = fields(evidence, ("version", "scope", "confined", "resumable", "execution"))
        observed["settings"] = fields(evidence.get("settings") or {},
                                      ("harness", "model", "effort", "fast", "persistent"))
        task["verification"] = observed
    return task


def public_machine(row):
    machine = fields(row, MACHINE_FIELDS)
    machine["host_gate"] = resources.host_gate(row)
    if diagnostics := resource_diagnostics.describe(row, row.get("diagnostics")):
        machine["diagnostics"] = diagnostics
        machine["resource_notes"] = resource_diagnostics.explain(row, diagnostics)
    machine.update(resources.public_drains(row, "active"))
    machine.update(dashboard_resources.numbers(row, dashboard_resources.METRICS))
    if isinstance(row.get("last_known"), dict):
        machine["last_known"] = fields(row["last_known"], ("at", "state", "occupied", "slots"))
    pools = row.get("pools")
    keys = ("harness", "model", "free", "blocker", "reserved", "worker_share", "provider_slots", "local_limit")
    machine["pools"] = []
    for pool in pools if isinstance(pools, list) else ():
        if isinstance(pool, dict):
            public = fields(pool, keys)
            public.update(dashboard_resources.quota(pool))
            public.update(resources.public_drains(pool, "reserved"))
            if isinstance(pool.get("registration_warning"), str):
                public["registration_warning"] = pool["registration_warning"][:240]
            machine["pools"].append(public)
    for field in ("current", "latest", "provider_blockers"):
        values = row.get(field)
        machine[field] = ({key: value for key, value in values.items() if isinstance(value, str)}
                          if isinstance(values, dict) else {})
    return machine


def snapshot(network, home, include_finished, *, before=None, task=None):
    """Keep partial coverage explicit, including independently failed load and list calls."""
    def read(**body):
        return client.live(network, home, dict(request=uuid.uuid4().hex,
                                               project=mailbox.local_project(home), body=body))

    if task is not None:
        found = read(action="status", task=task)
        return dict(tasks=[public_task(found["task"])] if "task" in found else [],
                    unavailable={name: {"tasks": str(reason)[:200]}
                                 for name, reason in found.get("unavailable", {}).items()})
    query = dict(action="list", all=include_finished)
    if before is not None:
        query.update(before=before)
    with ThreadPoolExecutor(max_workers=2) as pool:
        loads = pool.submit(read, action="load")
        tasks = pool.submit(read, **query)
        load, listing = loads.result(), tasks.result()
    unavailable = {}
    for field, reply in (("load", load), ("tasks", listing)):
        for name, reason in reply["unavailable"].items():
            unavailable.setdefault(name, {})[field] = str(reason)[:200]
    return dict(machines={name: public_machine(row) for name, row in load["machines"].items()},
                tasks=[public_task(t) for t in listing["tasks"]], unavailable=unavailable,
                before=listing.get("before"))


class Snapshots:
    """Coalesce simultaneous local tabs. Read history only on explicit request."""
    def __init__(self, config, interval, wait):
        if not 1 <= interval <= 3600:
            raise ValueError("dashboard interval must be between 1 and 3600 seconds")
        self.config, self.interval, self.wait = config, interval, wait
        self.locks = {key: threading.Lock() for key in (False, True)}
        self.cache = {}
        self.resources = dashboard_resources.History()
        self.activity = dashboard_activity.Activity(interval) if config is not None else None

    def close(self):
        if self.activity is not None:
            self.activity.close()

    def read(self, history, *, before=None, task=None, collect=False):
        # Cache only initial views. Cursors and exact lookups never share their data.
        if before is not None or task is not None:
            if self.config is None:
                from . import dashboard_demo
                data = dashboard_demo.sample(history)
                data["tasks"] = [t for t in data["tasks"] if t["id"] == task]
            else:
                data = snapshot(dashboard_activity.ReadMesh(self.config, self.wait), Path.home(), history,
                                before=before, task=task)
            return self.encode(data)
        with self.locks[history]:
            cached = self.cache.get(history)
            if cached:
                saved, raw, partial = cached
                reusable = self.activity.unchanged(collect) if partial else time.monotonic() - saved < min(2, self.interval)
                if reusable:
                    return raw
            if self.config is None:
                from . import dashboard_demo
                data = dashboard_demo.sample(history)
            else:
                network = dashboard_activity.ReadMesh(self.config, self.wait)
                if not history:
                    network = self.activity.begin(network, collect)
                data = snapshot(network, Path.home(), history)
                if not history:
                    self.activity.annotate(data, public_machine=public_machine, public_task=public_task)
                    self.resources.attach(data["machines"], time.time())
            raw = self.encode(data)
            self.cache[history] = (time.monotonic(), raw, bool(data.get("refreshing")))
            return raw

    def encode(self, data):
        for task in data.get("tasks", []):
            harness = task.get("harness")
            if isinstance(harness, str):
                task["harness_label"] = HARNESS_LABELS.get(harness.casefold(), harness)
        data.update(demo=self.config is None, interval=self.interval, at=time.time())
        return json.dumps(data, allow_nan=False, separators=(",", ":")).encode()


class Handler(BaseHTTPRequestHandler):
    """Serve a fixed set of assets and two public metadata views. No file or command proxy."""
    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # A tab may close before a history query returns.

    def reply(self, code, content, body=b""):
        self.send_response(code)
        self.send_header("Content-Type", content if content == "application/wasm" else content + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.path == "/api/active" and code == 200:
            # The metadata cache is shared across viewers, their login is not.
            self.send_header("X-Rally-Terminals", dashboard_terminal.access(self.server, self.headers))
            self.send_header("X-Rally-Dispatch", "1" if self.can_dispatch() else "0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        origin = self.server.origins.get(self.headers.get("Host"), "")
        channel = origin.replace("http", "ws", 1)
        self.send_header("Content-Security-Policy",
                         f"default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' {channel}; "
                         "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def can_dispatch(self):
        return (self.server.dispatch is not None and self.server.snapshots.config is not None
                and dashboard_terminal.viewer(self.server, self.headers))

    def do_POST(self):
        def error(code, message):
            self.reply(code, "application/json", json.dumps(dict(error=message)).encode())
        dispatch = self.path in ("/api/dispatch/preflight", "/api/dispatch/submit")
        if not dispatch and self.path not in ("/api/terminal", "/api/inventory"):
            return error(405, "Unsupported operation.")
        if not dashboard_terminal.authorized(self.server, self.headers) or (dispatch and not self.can_dispatch()):
            return error(403, "Open the private HTTPS dashboard as the dashboard host’s Tailscale owner.")
        # Allow for JSON escaping of a valid 16 KiB task. Other controls keep
        # their existing lower limit.
        limit = 51200 if self.path == "/api/dispatch/submit" else 25600
        lengths = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or self.headers.get_all("Content-Type") != ["application/json"]
                or len(lengths) != 1 or len(lengths[0]) > 5 or not lengths[0].isascii()
                or not lengths[0].isdigit() or not 0 < int(lengths[0]) <= limit):
            return error(400, "Expected a bounded JSON request.")
        try:
            self.connection.settimeout(5)
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError
            data = json.loads(raw.decode())
        except (OSError, ValueError, RecursionError):
            return error(400, "Invalid JSON request.")
        if dispatch:
            try:
                if self.path == "/api/dispatch/preflight":
                    status, result = self.server.dispatch.preview(data)
                else:
                    status, result = self.server.dispatch.submit(data)
            except (AttributeError, *mesh.ERRORS):
                if self.path == "/api/dispatch/preflight":
                    return error(503, "Placement unavailable. Check the dashboard host and run rally doctor.")
                return error(503, "Dispatch unconfirmed. Check the request ID on the dashboard host.")
            return self.reply(status, "application/json", json.dumps(result, allow_nan=False).encode())
        if self.path == "/api/inventory":
            if self.server.snapshots.config is None:
                return error(405, "The demo only changes browser data.")
            try:
                result = dashboard_inventory.apply(self.server.snapshots, data)
            except (AttributeError, *mesh.ERRORS):
                return error(409, "Change unconfirmed. Check inventory and Changes before retrying.")
            return self.reply(200, "application/json", json.dumps(result).encode())
        try:
            result = self.server.bridge.exchange(data)
        except terminal.Unavailable as exc:
            return error(409, str(exc))
        except mesh.ERRORS:
            return error(503, "Worker did not confirm terminal access.")
        self.reply(200, "application/json", json.dumps(result).encode())

    def do_GET(self):
        host = self.headers.get("Host", "")
        origin = self.server.origins.get(host)
        navigation = (self.path == "/" and self.headers.get("Sec-Fetch-Mode") == "navigate"
                      and self.headers.get("Sec-Fetch-Dest") == "document")
        if (not origin or self.headers.get("Origin", origin) != origin
                or (not navigation and self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"))):
            return self.reply(403, "text/plain")
        if self.path == "/api/terminal/live":
            return dashboard_live.handle(self)
        if self.path in ASSETS:
            file, content = ASSETS[self.path]
            raw = (WEB / file).read_bytes()
            if content == "application/wasm":
                raw = base64.b64decode(raw)
            return self.reply(200, content, raw)
        if self.path == "/api/inventory":
            viewer = dashboard_terminal.viewer(self.server, self.headers)
            if (dashboard_terminal.single(self.headers, "X-Rally-Dashboard") != "1"
                    or (not viewer and not self.server.inventory_local)):
                return self.reply(403, "application/json", b'{"error":"Open the private dashboard as its owner."}')
            try:
                data = dashboard_inventory.snapshot(self.server.snapshots, viewer)
                raw = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
            except (AttributeError, *mesh.ERRORS):
                return self.reply(503, "application/json", b'{"error":"Inventory refresh failed."}')
            return self.reply(200, "application/json", raw)
        if self.path not in ("/api/active", "/api/all"):
            return self.reply(404, "text/plain")
        if self.headers.get("X-Rally-Dashboard") != "1":
            return self.reply(403, "text/plain")
        history = self.path == "/api/all"
        before = self.headers.get("X-Rally-Before")
        task = self.headers.get("X-Rally-Task")
        if ((not history and (before is not None or task is not None))
                or (task is not None and (before is not None or not mailbox.KEY.fullmatch(task)))):
            return self.reply(400, "application/json", b'{"error":"Invalid history request."}')
        collect = not history and self.headers.get("X-Rally-Collect") == "1"
        try:
            raw = self.server.snapshots.read(history, before=before, task=task, collect=collect)
        except (AttributeError, *mesh.ERRORS):
            return self.reply(503, "application/json", b'{"error":"Fleet refresh failed. Check rally load and rally list."}')
        return self.reply(200, "application/json", raw)


class DashboardServer(ThreadingHTTPServer):
    def server_close(self):
        if hasattr(self, "snapshots"):
            self.snapshots.close()
        super().server_close()


def server(port, snapshots, *, allow_submit=False):
    if not 0 <= port <= 65535:
        raise ValueError("invalid dashboard port")
    address = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))
    http = DashboardServer((address, port), Handler)
    hosts = {f"{host}:{http.server_port}" for host in (address, "localhost")}
    if http.server_port == 80:
        hosts.update((address, "localhost"))
    http.origins = {host: "http://" + host for host in hosts}
    http.snapshots, http.operator = snapshots, None
    http.inventory_local = False
    http.dispatch = dashboard_dispatch.Dispatch(snapshots) if allow_submit and snapshots.config is not None else None
    http.bridge = dashboard_terminal.Bridge(snapshots)
    return http


def run(config, *, port, interval, wait, local=False, https_port=None, allow_submit=False):
    if allow_submit and (local or config is None):
        raise ValueError("--allow-submit requires the private HTTPS dashboard without --local or --demo")
    with server(port, Snapshots(config, interval, wait), allow_submit=allow_submit) as http:
        host, port = http.server_address
        mode = "demo" if config is None else "read-only"
        try:
            if local or config is None:
                http.inventory_local = local
                print(f"Rally dashboard ({mode})  http://{host}:{port}/", flush=True)
                http.serve_forever()
                return
            with dashboard_serve.publish(http, https_port) as (url, process):
                print(f"Rally dashboard (private tailnet)  {url}", flush=True)
                http.timeout = 0.5
                while True:
                    dashboard_serve.require_running(process)
                    http.handle_request()
        except KeyboardInterrupt:
            pass
