"""Manage one foreground Tailscale Serve reverse proxy for a dashboard."""
from __future__ import annotations

from contextlib import contextmanager
import re
import subprocess
import time

from . import mesh


def routes(config):
    """Both persistent and session-scoped listeners reserve their HTTPS port."""
    yield config
    for route in (config.get("Foreground") or {}).values():
        yield from routes(route)


def select_port(config, requested):
    reserved = set()
    for route in routes(config):
        reserved.update(int(port) for port in route.get("TCP") or {})
        for field in ("Web", "AllowFunnel"):
            for address in route.get(field) or {}:
                reserved.add(int(address.rsplit(":", 1)[1]))
    if requested is not None:
        if not 1 <= requested <= 65535:
            raise ValueError("invalid dashboard HTTPS port")
        if requested in reserved:
            raise ValueError(f"Tailscale already uses port {requested}. Choose another --https-port.")
        return requested
    for port in (443, 8443, 9443):
        if port not in reserved:
            return port
    raise ValueError("Default Tailscale ports are in use. Choose a free --https-port.")


def device_name(state):
    name = state["Self"]["DNSName"].rstrip(".")
    if state["BackendState"] != "Running" or not re.fullmatch(r"[a-zA-Z0-9][-a-zA-Z0-9.]*", name):
        raise ValueError("Tailscale requires an online device with a DNS name. Try dashboard --local.")
    if name not in (state.get("CertDomains") or []):
        raise ValueError("Tailscale HTTPS is unavailable for this device. Check tailnet HTTPS or use --local.")
    return name


def installed(config, endpoint, target):
    for route in routes(config):
        if (route.get("AllowFunnel") or {}).get(endpoint):
            raise ValueError("Refusing an internet-facing dashboard route.")
    for route in routes(config):
        entry = (route.get("Web") or {}).get(endpoint, {})
        handler = (entry.get("Handlers") or {}).get("/", {})
        if handler.get("Proxy", "").rstrip("/") == target:
            return True
    return False


def require_running(process):
    if process.poll() is not None:
        raise RuntimeError(f"Tailscale Serve stopped (exit {process.returncode}). "
                           "Check tailscale serve status or use dashboard --local.")


@contextmanager
def publish(http, requested=None):
    """The foreground CLI releases only its own route on exit."""
    state = mesh.tailscale("status", "--json")
    name = device_name(state)
    user = (state.get("User") or {}).get(str(state["Self"].get("UserID"))) or {}
    login = user.get("LoginName")
    port = select_port(mesh.tailscale("serve", "status", "--json"), requested)
    endpoint = f"{name}:{port}"
    authority = name if port == 443 else endpoint
    target = "http://%s:%d" % http.server_address
    process = subprocess.Popen(["tailscale", "serve", f"--https={port}", target],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 12
        while True:
            require_running(process)
            if installed(mesh.tailscale("serve", "status", "--json"), endpoint, target):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Tailscale Serve did not register the private route. "
                                   "Check tailscale serve status or use dashboard --local.")
            time.sleep(0.2)
        http.origins[authority] = "https://" + authority
        http.origins[endpoint] = "https://" + authority
        if isinstance(login, str) and login and not state["Self"].get("Tags"):
            http.operator = login
        yield "https://" + authority + "/", process
    finally:
        http.operator = None
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
