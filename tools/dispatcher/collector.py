"""Read the active Codex app-server observations. Never start a thread or turn."""
from __future__ import annotations

import json
import os
import platform
import selectors
import subprocess
import time

from . import mailbox, meter, orders, refresh
from .placement import number

HARNESS = "codex"
SOURCE = "rally-dedicated-v1"
LOGIN_SOURCE = "rally-login-v1"
READ_TIMEOUT = 20
SHUTDOWN_TIMEOUT = 2
MEASUREMENT_WAIT = READ_TIMEOUT + SHUTDOWN_TIMEOUT + 1


def location(path, *, active=False):
    return path.absolute().with_name(path.name + (".login" if active else ".meter"))


class ObservationError(ValueError):
    """Only fixed diagnostic text may leave the local collection process."""


class LoginChanged(ObservationError):
    """Discard all readings when the account changes between requests."""


class Reader:
    def __init__(self, process):
        self.process = process
        self.buffer = b""
        self.deadline = time.monotonic() + READ_TIMEOUT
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
        window = dict(status="ok" if used < 100 else "exhausted", pct_remaining=100 - used, resets_at=reset)
        duration = reading.get("windowDurationMins")
        if type(duration) is int and duration > 0:
            window["window_minutes"] = duration
        windows.append(window)
    if not windows:
        if exhausted:
            raise ObservationError("Codex quota exhausted. No window reported.")
        raise ObservationError("Codex did not return quota windows.")
    model = selected_model(reader)
    # Never combine one account's limits with another account's model list.
    # Both replies stay in this process and are discarded with the observation.
    if account != reader.call("account/read", refreshToken=False)["account"]:
        raise LoginChanged("Codex login changed during collection. Check the next reading.")
    return dict(harness=HARNESS, auth_verified=True, auth_state="signed_in",
                model=model, model_verified=True,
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
                proc.wait(timeout=SHUTDOWN_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def collect(fd, path, pool_id, *, local_slots=None):
    started = time.time()
    try:
        row = probe(path.parent)
        reason = None
        if row["auth_state"] == "signed_out":
            reason = "Codex signed out."
        elif row["status"] == "exhausted":
            reason = "Codex quota exhausted."
    except (ValueError, OSError, KeyError, AttributeError, TypeError, OverflowError,
            RecursionError, subprocess.SubprocessError) as exc:
        # Invalidate a prior positive observation immediately. Never log raw replies or account data.
        row = dict(harness=HARNESS, auth_verified=False, model_verified=False, status="unavailable", windows=[])
        if isinstance(exc, LoginChanged):
            row["issue"] = "login_changed"
        reason = str(exc) if isinstance(exc, ObservationError) else "Cannot confirm Codex observations. Check CLI and login."
    source = LOGIN_SOURCE if local_slots is not None else SOURCE
    refresh.publish(fd, path.name, pool_id, dict(source=source, observed_at=started, pools={pool_id: row}))
    if reason:
        # A valid exhausted reading has been published. Failure to observe is a
        # different outcome, even when both prevent new work.
        result = dict(ok=False, error=reason, measured=row["status"] == "exhausted")
        if row.get("issue") == "login_changed":
            result["login_changed"] = True
        return result
    return dict(ok=True, observed_at=started, model=row["model"], local_limit=local_slots or meter.DEDICATED_LIMIT,
                provider_slots=None)


def _refresh_due(fd, config, config_path, path, now):
    """Check the owner's opt-in and evidence under the same lock as collect --watch."""
    try:
        current = refresh.saved(fd, config_path.name)
    except ValueError:
        return False
    if (current.get("recover_login") is not True or current.get("login_cache") != str(path)
            or current.get("login_pool") != config["login_pool"]
            or current.get("members") != config.get("members")
            or current.get("workers") != config.get("workers")
            or current["node"]["ttl"] != config["node"]["ttl"]
            or current.get("provider_ttl", 90) != config.get("provider_ttl", 90)
            or meter.login_slots(current) != meter.login_slots(config)):
        return False
    lifetimes = (config["node"]["ttl"], config.get("provider_ttl", 90))
    if not all(number(v) and v > 0 for v in lifetimes):
        return False
    try:
        previous = mailbox.read(fd, path.name, mailbox.MAX_REQUEST)
    except FileNotFoundError:
        return True
    if previous.get("source") != LOGIN_SOURCE or set(previous.get("pools", {})) != {config["login_pool"]}:
        return False
    row = previous["pools"][config["login_pool"]]
    if row.get("harness") != HARNESS:
        return False
    at = previous.get("observed_at")
    if not number(at) or at > now or now - at >= min(30, min(lifetimes) / 2):
        return True
    if row.get("issue") == "login_changed":
        return now - at >= 5
    # A reset invalidates even recently observed capacity. Never infer a refill.
    return any(number(w.get("resets_at")) and w["resets_at"] <= now for w in row.get("windows", []))


def recover(config, config_path):
    """Receiver-side fallback. Never hold up the work loop or compete with a watcher."""
    if (config_path is None or config.get("recover_login") is not True
            or not config.get("login_pool") or platform.system() != "Linux"):
        return
    while True:
        try:
            run(config, config_path, watch=False, recovery=True)
        except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError, RuntimeError):
            # A running watcher owns the lock. A foreign file, malformed
            # roster or invalid permissions must also prevent collection.
            pass
        time.sleep(5)


def run(config, config_path, *, watch, recovery=False, measurement=False):
    pool_id = config.get("dedicated_pool")
    active = bool(config.get("login_pool"))
    if recovery and (not active or watch or config.get("recover_login") is not True):
        raise ValueError("Receiver recovery requires an active-login worker with recover_login enabled.")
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
    # A scheduled measurement can coincide with a brief receiver refresh.
    # Allow one reader timeout plus shutdown. All other callers stay nonblocking.
    scheduled = measurement and not watch and not recovery
    try:
        with refresh.locked(path.parent, wait_seconds=MEASUREMENT_WAIT if scheduled else 0) as fd:
            if scheduled and refresh.saved(fd, config_path.name) != config:
                raise ValueError("Worker roster changed before collection. Retry with the current roster.")
            if recovery:
                if not _refresh_due(fd, config, config_path, path, time.time()):
                    return 0
                result = collect(fd, path, pool_id, local_slots=local_slots)
                return int(not (result["ok"] or result.get("measured")))
            while True:
                result = collect(fd, path, pool_id, local_slots=local_slots)
                print(json.dumps(result), flush=True)
                if not watch:
                    return int(not (result["ok"] or (measurement and result.get("measured"))))
                time.sleep(5 if result.get("login_changed") else 30)
    except KeyboardInterrupt:
        return 130


class DemandRefresh(refresh.DemandRefresh):
    def __init__(self, config, config_path, wake):
        super().__init__(config, config_path, wake, harness=HARNESS, pool_key="login_pool")

    def enabled(self):
        return self.config.get("recover_login") is True and super().enabled()

    def retryable(self, denied):
        return denied["reason"] == "active login changed during collection" or super().retryable(denied)

    def collect(self):
        return not run(self.config, self.path, watch=False, recovery=True)
