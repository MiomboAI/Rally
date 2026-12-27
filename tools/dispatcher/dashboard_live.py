"""One browser WebSocket and one authenticated worker stream per open terminal."""
from __future__ import annotations

from contextlib import suppress
import select
import socket
import time
import uuid

from . import dashboard_socket as ws, dashboard_terminal, mesh, terminal, terminal_wire as wire


def request(message):
    if not isinstance(message, dict) or message.keys() != {"task", "machine", "generation", "cols", "rows"}:
        raise terminal.Unavailable("Select a running task to connect.")
    target = message["machine"]
    if not isinstance(target, str):
        raise terminal.Unavailable("Invalid terminal destination.")
    body = dict(task=message["task"], generation=message["generation"])
    terminal.validate(dict(body, action="terminal"))
    size = dict(cols=message["cols"], rows=message["rows"])
    wire.dimensions(size)
    return dict(stream="terminal-v1", request=uuid.uuid4().hex, target=target, body=body, size=size)


def events(browser, worker=None):
    """One bounded write at a time. A disconnected client never queues input for later."""
    sockets = [browser] if worker is None else [browser, worker]
    last_seen = time.monotonic()
    ping = last_seen + 15
    while True:
        now = time.monotonic()
        if now - last_seen > 45:
            raise EOFError
        if now >= ping:
            ws.frame(browser, 9)
            ping = now + 15
        ready = select.select(sockets, [], [], ping - now)[0]
        if worker is not None and worker in ready:
            message = wire.receive(worker, limit=wire.MAX_OUTPUT)
            if isinstance(message, dict):
                check_error(message)
                wire.dimensions(message)
            ws.send(browser, message)
        if browser in ready:
            message = ws.receive(browser)
            last_seen = time.monotonic()
            if message is not None:
                if isinstance(message, dict):
                    wire.dimensions(message)
                yield message


def check_error(message):
    if isinstance(message, dict) and isinstance(message.get("error"), str):
        raise terminal.Unavailable(message["error"][:180])


def relay(browser, views, order):
    target = order["target"]
    network = mesh.Mesh(views.config, views.wait)
    with network.open_peer(target) as worker:
        worker.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        worker.settimeout(8)
        with worker.makefile("wb") as stream:
            mesh.write(stream, order)
        try:
            ack = wire.receive(worker)
        except (ValueError, EOFError):
            raise terminal.Unavailable("Worker did not confirm streaming support. Check its Rally version.") from None
        check_error(ack)
        if ack != dict(destination=target, request=order["request"]):
            raise terminal.Unavailable("Worker did not confirm the selected destination.")
        initial = wire.receive(worker)
        check_error(initial)
        if not isinstance(initial, dict) or initial.pop("ready", None) is not True:
            raise terminal.Unavailable("Worker did not verify the running task.")
        wire.dimensions(initial)
        ws.send(browser, dict(initial, ready=True))
        for data in events(browser, worker):
            wire.send(worker, data)


def simulate(browser, order):
    from .dashboard_demo import sample
    if not any(t["state"] == "running" and t["id"] == order["body"]["task"]
               and t["generation"] == order["body"]["generation"] and t["machine"] == order["target"]
               for t in sample(False)["tasks"]):
        raise terminal.Unavailable("No matching demo attempt.")
    ws.send(browser, dict(order["size"], ready=True))
    ws.send(browser, b"\033[1;94mRally\033[0m   Demo terminal\r\n"
            b"Input is simulated. No commands run on a worker.\r\n\r\n\033[92m>\033[0m ")
    for data in events(browser):
        if isinstance(data, bytes):
            data = data.replace(b"\r", b"\r\n\033[92m>\033[0m ").replace(b"\x7f", b"\b \b")
        ws.send(browser, data)


def handle(handler):
    if not dashboard_terminal.authorized(handler.server, handler.headers, websocket=True):
        return handler.reply(403, "text/plain")
    if not ws.upgrade(handler):
        return handler.reply(400, "text/plain")
    browser = handler.connection
    with suppress(OSError):
        try:
            order = request(ws.receive(browser))
            views = handler.server.snapshots
            if views.config is None:
                simulate(browser, order)
            else:
                relay(browser, views, order)
        except EOFError:
            pass
        except terminal.Unavailable as exc:
            ws.send(browser, dict(error=str(exc)))
        except mesh.ERRORS:
            ws.send(browser, dict(error="Terminal connection failed. Check the worker and reconnect."))
        finally:
            ws.frame(browser, 8, b"\x03\xe8")
