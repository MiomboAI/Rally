"""One-shot, uncached browser interaction with an exact Rally attempt."""
from __future__ import annotations

import threading
import uuid

from . import mesh, terminal


def single(headers, key):
    values = headers.get_all(key, [])
    return values[0] if len(values) == 1 else None


def viewer(http, headers):
    """Whether to offer controls. Each terminal request must still pass authorized()."""
    origin = http.origins.get(single(headers, "Host"))
    if not origin:
        return False
    if http.snapshots.config is None:
        return origin.startswith("http://")
    return (origin.startswith("https://") and bool(http.operator)
            and single(headers, "Tailscale-User-Login") == http.operator)


def access(http, headers):
    """Per-viewer controls hint. Never include the host's login."""
    if viewer(http, headers):
        return "1"
    origin = http.origins.get(single(headers, "Host"), "")
    if origin.startswith("https://") and not http.operator:
        return "no-owner"
    return "0"


def authorized(http, headers, *, websocket=False):
    origin = http.origins.get(single(headers, "Host"))
    # Browsers can omit Fetch Metadata for WebSocket upgrades. Exact Origin
    # and the terminal subprotocol are still mandatory for every upgrade.
    if (not origin or single(headers, "Origin") != origin
            or ((not websocket or "Sec-Fetch-Site" in headers) and single(headers, "Sec-Fetch-Site") != "same-origin")
            or (not websocket and single(headers, "X-Rally-Dashboard") != "1")):
        return False
    return viewer(http, headers)


class Bridge:
    """Never put terminal input into the task outbox, history, logs or retry path."""
    def __init__(self, views):
        self.views = views
        self.demo_lines = {}
        self.lock = threading.Lock()

    def exchange(self, data):
        if not isinstance(data, dict) or not isinstance(data.get("machine"), str) or "action" in data:
            raise terminal.Unavailable("expected a task on a named worker")
        machine = data.pop("machine")
        body = dict(data, action="terminal")
        terminal.validate(body)
        if self.views.config is None:
            return self.demo(machine, body)
        network = mesh.Mesh(self.views.config, self.views.wait)
        if machine not in network.workers:
            raise terminal.Unavailable("worker is outside the current roster")
        key = uuid.uuid4().hex
        response = network.call(machine, dict(target=machine, project="", request=key, body=body))
        if response.get("request") != key or response.get("destination") != machine:
            raise terminal.Unavailable("worker did not confirm the terminal request")
        if isinstance(response.get("terminal_error"), str):
            raise terminal.Unavailable(response["terminal_error"][:180])
        view = response.get("terminal")
        geometry = ("rows", "cols", "cursor_x", "cursor_y")
        if (not isinstance(view, dict) or not isinstance(view.get("screen"), str)
                or len(view["screen"]) > terminal.SCREEN_LIMIT or type(view.get("cursor_visible")) is not bool
                or not all(type(view.get(k)) is int and 0 <= view[k] <= 65535 for k in geometry)):
            raise terminal.Unavailable("worker did not return a terminal screen, check its Rally version")
        return {k: view[k] for k in (*geometry, "cursor_visible", "screen")}

    def demo(self, machine, body):
        from .dashboard_demo import sample
        task = body["task"]
        if not any(t["state"] == "running" and t["id"] == task and t["machine"] == machine
                   and t["generation"] == body["generation"] for t in sample(False)["tasks"]):
            raise terminal.Unavailable("no matching demo attempt")
        with self.lock:
            line = self.demo_lines.get(task, "")
            if body.get("key") == "Enter":
                line += "\n"
            elif body.get("key") == "BSpace":
                line = line[:-1]
            line = (line + body.get("text", ""))[-4096:]
            self.demo_lines[task] = line
        screen = "Rally demo · input is simulated. Nothing runs.\n\n" + line
        return dict(screen=screen, cols=90, rows=24, cursor_visible=True,
                    cursor_x=len(line.split("\n")[-1]) % 90, cursor_y=min(23, screen.count("\n")))
