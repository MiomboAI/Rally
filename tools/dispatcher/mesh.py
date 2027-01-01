"""Rally peer transport. Only registered stable tailnet device identities are peers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import cached_property
import errno
import ipaddress
import json
from pathlib import Path
import socket
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time

from . import mailbox, packets

ROOT = Path.home() / ".local/state/rally"
PORT = 47128
MISSING_CLI = ("The tailscale command is missing from PATH. On macOS enable the Tailscale CLI "
               "or put the app's bundled command on PATH.")
HISTORY_PAGES = 5  # per worker, per explicit history request
LIMIT = packets.WIRE_LIMIT + 2 * mailbox.MAX_REQUEST
ERRORS = (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error, OverflowError, subprocess.SubprocessError)
_MAC_LOOKUP = threading.Lock()
_MAC_QUEUE = 8
_MAC_IDENTITY = 20


@contextmanager
def _identity_slot(*, incoming=False):
    """The macOS app handles CLI launches poorly in bursts. Never queue socket I/O here."""
    if sys.platform != "darwin":
        yield
        return
    # Simultaneous desks can spend the whole short queue allowance
    # behind healthy lookups. Let a receiver borrow from the cold-start
    # allowance without extending the combined wait or caching identity.
    deadline = time.monotonic() + _MAC_QUEUE + _MAC_IDENTITY if incoming else None
    if not _MAC_LOOKUP.acquire(timeout=_MAC_IDENTITY if incoming else _MAC_QUEUE):
        raise TimeoutError("local Tailscale identity check busy")
    try:
        yield deadline
    finally:
        _MAC_LOOKUP.release()


def tailscale(*args, deadline=None):
    # A cold app launch, especially under launchd, can exceed five seconds.
    mac_lookup = sys.platform == "darwin" and args and args[0] in ("status", "whois")
    timeout = _MAC_IDENTITY if mac_lookup else 5
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError("local Tailscale identity check expired")
    return json.loads(subprocess.run(["tailscale", *args], check=True, capture_output=True,
                                     text=True, timeout=timeout).stdout)


def registry(path):
    try:
        return validate_registry(json.loads(path.read_text()))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid roster JSON at line {exc.lineno}, column {exc.colno}") from None


def validate_registry(config):
    if not isinstance(config, dict) or "members" not in config:
        raise ValueError("Rally roster must be a JSON object with members")
    members = config["members"]
    if (not isinstance(members, dict) or not members
            or not all(mailbox.SLUG.fullmatch(k) and isinstance(v, str) and v for k, v in members.items())
            or len(set(members.values())) != len(members)):
        raise ValueError("Rally needs distinct fleet names and stable device IDs")
    for field in ("workers", "terminal_hosts", "inventory_hosts", "verify_hosts"):
        if field not in config:
            continue
        workers = config[field]
        if (not isinstance(workers, list) or not all(isinstance(w, str) and w in members for w in workers)
                or len(set(workers)) != len(workers)):
            raise ValueError(f"{field} must list distinct names from members")
    if type(config.get("port", PORT)) is not int or not 1 <= config.get("port", PORT) <= 65535:
        raise ValueError("expected a valid Rally port")
    interval = config.get("interval", 15)
    if type(interval) not in (int, float) or not 0 < interval < float("inf"):
        raise ValueError("invalid Rally cycle interval")
    # An initiator without a local Tailscale daemon (for example a hosted
    # desk whose tailnet access is an HTTP CONNECT tunnel) names itself and
    # pins member addresses in its private roster instead of querying a
    # daemon. Receivers still verify the sender by whois against the roster.
    if "self" in config and (not isinstance(config["self"], str) or config["self"] not in members):
        raise ValueError("self must name a roster member")
    if "addresses" in config:
        addresses = config["addresses"]
        if (not isinstance(addresses, dict)
                or not all(name in members and isinstance(ip, str)
                           and ipaddress.ip_address(ip).version == 4
                           and ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10")
                           for name, ip in addresses.items())):
            raise ValueError("addresses must map roster members to tailnet IPv4 addresses")
    if "connect_proxy" in config:
        host, sep, port = str(config["connect_proxy"]).rpartition(":")
        if not sep or not host or not port.isdigit() or not 1 <= int(port) <= 65535:
            raise ValueError("connect_proxy must be host:port")
    return config


def address(entry):
    for value in entry["TailscaleIPs"]:
        ip = ipaddress.ip_address(value)
        if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
            return value
    raise ValueError("missing private mesh IPv4 address")


def identity(ip, members, *, deadline=None):
    entry = tailscale("whois", "--json", ip, deadline=deadline)["Node"]
    # Peers in the netmap can omit MachineAuthorized entirely. The local
    # daemon's IP-to-StableID mapping and the enrolled roster identify them.
    if entry.get("MachineAuthorized", True) is True and not entry.get("Expired"):
        for name, device in members.items():
            if entry["StableID"] == device:
                return name
    raise ValueError("unrecognized fleet device")


def write(stream, data):
    raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > LIMIT:
        raise ValueError("oversized peer message")
    stream.write(raw + b"\n")
    stream.flush()


def read(stream):
    raw = stream.readline(LIMIT + 2)
    if len(raw) > LIMIT + 1 or not raw.endswith(b"\n"):
        raise ValueError("missing or oversized peer message")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("invalid peer message")
    return data


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
        try:
            with _identity_slot(incoming=True) as deadline:
                source = identity(self.client_address[0], self.server.members, deadline=deadline)
            request = read(self.rfile)
            if request.get("stream") == "terminal-v1" and self.server.accept_stream:
                self.connection.settimeout(5)
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return self.server.accept_stream(source, request, self.connection)
            response = self.server.accept_order(source, request)
        except ERRORS as exc:
            response = dict(error="peer could not confirm acceptance: " + type(exc).__name__, pending=True)
        try:
            write(self.wfile, response)
        except (BrokenPipeError, ConnectionResetError):
            pass  # The sender can recover the same durable receipt.


class Listener(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    accept_stream = None


class Mesh:
    def __init__(self, config, timeout=20):
        self.config = config
        self.members = config["members"]
        # Older rosters discover receivers by contacting each member.
        self.workers = frozenset(config.get("workers", self.members))
        self.timeout = max(1, timeout)
        self.port = config.get("port", PORT)

    # Delay network lookup until after the client has durably saved the order.
    @cached_property
    def state(self):
        return tailscale("status", "--json")

    @cached_property
    def local(self):
        return address(self.state["Self"])

    @cached_property
    def name(self):
        if "self" in self.config:
            if self.config["self"] in self.workers:
                raise ValueError("a self-named peer is initiator-only; workers verify identity via the daemon")
            return self.config["self"]
        return identity(self.local, self.members)

    @cached_property
    def addresses(self):
        nodes = [self.state["Self"], *(self.state.get("Peer") or {}).values()]
        return {node["ID"]: node for node in nodes}

    def listen(self, accept, *, stream=None):
        if self.name not in self.workers:
            raise ValueError("this peer is initiator-only and cannot run a receiver")
        listener = Listener((self.local, self.port), Handler)
        listener.members = self.members
        listener.accept_order = accept
        listener.accept_stream = stream
        return listener

    def open_peer(self, name):
        if name not in self.members:
            raise ValueError("target is not a registered fleet machine")
        if name not in self.workers:
            raise ValueError(f"{name} is initiator-only and cannot receive work")
        # Include the first read of cached properties. Concurrent first readers
        # can otherwise start one status process per worker on Python 3.12+.
        with _identity_slot():
            if self.name not in self.members:
                raise ValueError("origin not enrolled")
            pinned = self.config.get("addresses", {})
            if name in pinned:
                ip = pinned[name]
            else:
                device = self.members[name]
                if device not in self.addresses:
                    raise ValueError("machine absent from local mesh map")
                ip = address(self.addresses[device])
                if identity(ip, self.members) != name:
                    raise ValueError("mesh address changed")
        try:
            return self.connect(ip)
        except OSError as exc:
            # Only retry before opening a stream. A failed write or lost
            # response still requires resolution via the original receipt.
            if (exc.errno not in (errno.ECONNREFUSED, errno.EHOSTUNREACH, errno.ENETUNREACH,
                                  errno.EADDRNOTAVAIL) or name in pinned or self.config.get("connect_proxy")
                    or "state" not in vars(self)):
                raise
            with _identity_slot():
                current = Mesh(self.config, self.timeout)
                if current.name != self.name:
                    raise ValueError("origin identity changed") from None
                entry = current.addresses.get(self.members[name])
                if not entry:
                    raise
                updated = address(entry)
                if (updated, current.local) == (ip, self.local):
                    raise
                if identity(updated, current.members) != name:
                    raise ValueError("mesh address changed") from None
            return current.connect(updated)

    def call(self, name, message):
        with self.open_peer(name) as sock:
            with sock.makefile("rwb") as stream:
                write(stream, message)
                return read(stream)

    def connect(self, ip):
        proxy = self.config.get("connect_proxy")
        if not proxy:
            return socket.create_connection((ip, self.port), self.timeout,
                                            source_address=(self.local, 0))
        host, _, port = proxy.rpartition(":")
        sock = socket.create_connection((host, int(port)), self.timeout)
        try:
            sock.sendall(f"CONNECT {ip}:{self.port} HTTP/1.1\r\nHost: {ip}:{self.port}\r\n\r\n".encode())
            response = b""
            while b"\r\n\r\n" not in response and len(response) < 8192:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                response += chunk
            if not response.startswith(b"HTTP/1.1 200") and not response.startswith(b"HTTP/1.0 200"):
                raise ValueError("connect proxy refused tunnel: "
                                 + response.split(b"\r\n", 1)[0].decode(errors="replace")[:120])
            return sock
        except BaseException:
            sock.close()
            raise

    def query(self, name, message, *, before=None):
        """Read one peer, including all eligible pages and any partial failure."""
        body = message["body"]
        action = body["action"]

        if name not in self.workers:
            return dict(machine=name, role="initiator-only", state="initiator-only")
        received = []
        try:
            pages = 0
            while True:
                request = dict(body, before=before) if before is not None else body
                result = self.call(name, dict(message, target=name, body=request))
                if result.get("pending") or (action in ("load", "list") and "error" in result):
                    raise ValueError(result.get("error") or "destination response unconfirmed")
                if action == "load":
                    result.setdefault("role", "worker")
                if action != "list":
                    return result
                following = result.get("before")
                if following is not None and (type(following) is not int or not 0 < following < 2**63
                                              or before is not None and following >= before):
                    raise ValueError("invalid peer task cursor")
                if not isinstance(result.get("tasks"), list):
                    raise ValueError("missing peer task list")
                received.extend(result["tasks"])
                before = following
                pages += 1
                if before is None or (body.get("all") and pages >= HISTORY_PAGES):
                    return dict(tasks=received, before=before)
        except ERRORS as exc:
            row = dict(machine=name, role="worker", unreachable=True, reason=str(exc)[:200])
            if action == "list" and received:
                # Do not lose successful pages when a later read fails.
                row.update(tasks=received, before=before)
            return row

    def gather(self, message, *, cursors=None):
        def query(name):
            return self.query(name, message, before=cursors[name] if cursors else None)

        targets = self.members if cursors is None else cursors
        with ThreadPoolExecutor() as pool:
            return dict(zip(targets, pool.map(query, targets)))
