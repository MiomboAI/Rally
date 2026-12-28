"""Read the active Codex app-server observations. Never start a thread or turn."""
from __future__ import annotations

import fcntl
import json
import os
import platform
import selectors
import subprocess
import time
import uuid

from . import mailbox, meter, orders
from .placement import number

HARNESS = "codex"
SOURCE = "rally-dedicated-v1"
LOGIN_SOURCE = "rally-login-v1"


def location(path, *, active=False):
    return path.absolute().with_name(path.name + (".login" if active else ".meter"))


class ObservationError(ValueError):
    """Only fixed diagnostic text may leave the local collection process."""


class Reader:
    def __init__(self, process):
        self.process = process
        self.buffer = b""
        self.deadline = time.monotonic() + 20
        self.serial = 0

    def write(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def call(self, method, **params):
        self.serial += 1
        self.write(dict(id=self.serial, method=method, params=params))
        with selectors.DefaultSelector() as ready:
            ready.register(self.process.stdout, selectors.EVENT_READ)
            for _ in range(100):
                while b"\n" not in self.buffer:
                    remaining = self.deadline - time.monotonic()
                    if remaining <= 0 or not ready.select(remaining):
                        raise ObservationError("Codex account observation timed out.")
                    chunk = os.read(self.process.stdout.fileno(), 65536)
                    if not chunk or len(self.buffer) + len(chunk) > 4 * 1024 * 1024:
                        raise ObservationError("Missing or oversized Codex reply.")
                    self.buffer += chunk
                line, self.buffer = self.buffer.split(b"\n", 1)
                reply = json.loads(line)
                if "id" not in reply:  # App-server notifications carry no request ID.
                    continue
                if (reply["id"] != self.serial or "error" in reply or "method" in reply
                        or not isinstance(reply.get("result"), dict)):
                    raise ObservationError(f"Codex could not confirm {method}. Check login and CLI version.")
                return reply["result"]
        raise ObservationError("Too many notifications during Codex observation.")


def selected_model(reader):
    cursor, models, defaults = None, set(), set()
    for _ in range(20):
        page = reader.call("model/list", limit=100, includeHidden=False, cursor=cursor)
        for entry in page["data"]:
            name = entry["model"]
            if entry.get("hidden") is True or not orders.MODEL.fullmatch(name):
                continue
            models.add(name)
            if entry.get("isDefault") is True:
                defaults.add(name)
        cursor = page.get("nextCursor")
        if cursor is None:
            if len(defaults) != 1:
                raise ObservationError("Codex did not identify one recommended model.")
            return orders.default_model(models, defaults)
        if not isinstance(cursor, str) or not cursor or len(cursor) > 1024:
            break
    raise ObservationError("Incomplete Codex model list.")


def observe(reader):
    reader.call("initialize", clientInfo=dict(name="rally_meter", title="Rally", version="1"))
    reader.write(dict(method="initialized"))
    account = reader.call("account/read", refreshToken=False)["account"]
    if account is None:
        return dict(harness=HARNESS, auth_verified=False, auth_state="signed_out",
                    model_verified=False, status="unavailable", windows=[])
    if account.get("type") != "chatgpt":
        raise ObservationError("Collection requires an active ChatGPT login.")
    limits = reader.call("account/rateLimits/read")
    buckets = limits.get("rateLimitsByLimitId")
    bucket = buckets.get(HARNESS) if buckets else limits.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId") not in (None, HARNESS):
        raise ObservationError("Missing Codex quota bucket.")
    exhausted = bucket.get("rateLimitReachedType") is not None or limits.get("ordinaryUsageAllowed") is False
    windows = []
    for key in ("primary", "secondary"):
        reading = bucket.get(key)
        if reading is None:
            continue
        used, reset = reading["usedPercent"], reading["resetsAt"]
        if not number(used) or used > 100 or not number(reset) or reset <= time.time():
            raise ObservationError("Invalid or expired Codex quota window.")
        exhausted |= used == 100
        windows.append(dict(status="ok" if used < 100 else "exhausted", pct_remaining=100 - used, resets_at=reset))
    if not windows:
        if exhausted:
            raise ObservationError("Codex quota exhausted. No window reported.")
        raise ObservationError("Codex did not return quota windows.")
    return dict(harness=HARNESS, auth_verified=True, auth_state="signed_in",
                model=selected_model(reader), model_verified=True,
                status="exhausted" if exhausted else "ok", windows=windows)


def probe(directory):
    # A fresh local stdio child, never the user's persistent daemon.
    with subprocess.Popen([HARNESS, "app-server", "--listen", "stdio://"], cwd=directory,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            return observe(Reader(proc))
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def publish(fd, name, pool_id, data):
    """Replace only this collector's own private observation."""
    try:
        previous = mailbox.read(fd, name, mailbox.MAX_REQUEST)
    except FileNotFoundError:
        mailbox.publish(fd, name, data, mailbox.MAX_REQUEST)
    else:
        if not isinstance(previous, dict) or previous.get("source") != data["source"] or set(previous.get("pools", {})) != {pool_id}:
            raise ValueError("The collector path is occupied by another file.")
        temp = ".meter-" + uuid.uuid4().hex
        mailbox.publish(fd, temp, data, mailbox.MAX_REQUEST)
        os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)


def collect(fd, path, pool_id, *, local_slots=None):
    started = time.time()
    try:
        row = probe(path.parent)
        reason = None
        if row["auth_state"] == "signed_out":
            reason = "Codex signed out."
        elif row["status"] == "exhausted":
            reason = "Codex quota exhausted."
    except (ValueError, OSError, KeyError, AttributeError, TypeError, OverflowError, subprocess.SubprocessError) as exc:
        # Invalidate a prior positive observation immediately. Never log raw replies or account data.
        row = dict(harness=HARNESS, auth_verified=False, model_verified=False, status="unavailable", windows=[])
        reason = str(exc) if isinstance(exc, ObservationError) else "Cannot confirm Codex observations. Check CLI and login."
    source = LOGIN_SOURCE if local_slots is not None else SOURCE
    publish(fd, path.name, pool_id, dict(source=source, observed_at=started, pools={pool_id: row}))
    if reason:
        return dict(ok=False, error=reason)
    return dict(ok=True, observed_at=started, model=row["model"], local_limit=local_slots or meter.DEDICATED_LIMIT,
                provider_slots=None)


def run(config, config_path, *, watch):
    pool_id = config.get("dedicated_pool")
    active = bool(config.get("login_pool"))
    path = location(config_path, active=active)
    node = config.get("node", {})
    local_slots = None
    if active:
        if platform.system() != "Linux" or config.get("login_cache") != str(path):
            raise ValueError("Use the active-login collector beside its Linux worker roster.")
        pool_id = config["login_pool"]
        local_slots = meter.login_slots(config)
    elif (platform.system() != "Linux" or node.get("os") != "Linux" or not pool_id
            or node.get("pools") != {HARNESS: pool_id} or node.get("pool")
            or config.get("pool_cache") != str(path) or config.get("shares") or config.get("provider_cache") is not None):
        raise ValueError("Use a worker roster created with --dedicated. Shared pools need their own measured meter.")
    if path.parent.resolve() != path.parent:
        raise ValueError("Use a private directory without redirections.")
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Collection requires an owned private roster directory (0700).")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another collector is using this directory.") from None
        while True:
            result = collect(fd, path, pool_id, local_slots=local_slots)
            print(json.dumps(result), flush=True)
            if not watch:
                return int(not result["ok"])
            time.sleep(30)
    except KeyboardInterrupt:
        return 130
    finally:
        os.close(fd)
