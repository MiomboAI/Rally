"""Single-owner dispatcher and a persistent, opt-in cron watchdog."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .routes import desk_only
from .scope import atomic


ACTIONS = ("start", "watchdog", "service-status", "stop", "restart-proof")


def commands(subparsers):
    for name in ACTIONS:
        subparsers.add_parser(name)


def _enabled(root):
    # Absence permits a foreground service but never an unattended start.
    try:
        value = json.loads((root / "watchdog.json").read_text())
    except FileNotFoundError:
        return None
    if type(value) is not bool:
        raise ValueError("invalid watchdog policy")
    return value


def _persist(root, enabled):
    atomic(root / "watchdog.json", enabled)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Service:
    def __init__(self, root, once):
        self.root = root
        self.data = dict(pid=os.getpid(), mode="once" if once else "serve", since=time.time())
        atomic(root / "dispatcher.pid", self.data)

    def heartbeat(self):
        """Stamp cycle progress so staleness means no progress, not a long cycle.

        A production cycle observes every active attempt and probes every
        node; it routinely runs longer than the stale bound. The serve loop
        beats at each phase boundary, so only a hang inside one bounded
        helper request can age the stamp.
        """
        self.data["last_cycle"] = time.time()
        atomic(self.root / "dispatcher.pid", self.data)

    def sleep(self, interval):
        """Return true on a durable stop request. Only drain at a cycle boundary."""
        self.heartbeat()
        due = time.monotonic() + interval
        while _enabled(self.root) is not False:
            remaining = due - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(remaining, 0.25))
        return True


class AlreadyRunning(BlockingIOError):
    """The state directory already has an active supervisor."""


@contextmanager
def exclusive(root):
    """Only one process supervises a local state directory."""
    with (root / "dispatcher.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning("Another Rally process already owns this state directory. "
                                 "Check the running service before starting a second receiver.") from None
        yield


@contextmanager
def owner(root, once=False):
    """Apply the optional service watchdog policy under the local lock."""
    with exclusive(root):
        if not once and _enabled(root) is False:
            raise ValueError("dispatcher paused, use start to enable it")
        yield Service(root, once)


def _metadata(root):
    try:
        data = json.loads((root / "dispatcher.pid").read_text())
    except (FileNotFoundError, ValueError):
        return {}  # The lock precedes publication of the PID.
    return data if isinstance(data, dict) else {}


def status(root, interval=None, now=None):
    """The kernel owns liveness. Never signal, wait on or trust a saved PID.

    A running owner whose cycle timestamp has stopped advancing is stale,
    not healthy: ownership alone never proves the loop is cycling. The
    staleness bound matches conformance (three intervals, at least 120s,
    so a long probe cycle is not mistaken for a hang).
    """
    state = dict(enabled=_enabled(root) is True, running=False, pid=None,
                 stale=False, cycle_age_seconds=None)
    with (root / "dispatcher.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            state["running"] = True
            metadata = _metadata(root)
            for key in ("mode", "pid", "since", "last_cycle"):
                if key in metadata:
                    state[key] = metadata[key]
    if state["running"] and state.get("mode") == "serve":
        moment = time.time() if now is None else now
        bound = max(120, 3 * interval) if isinstance(interval, (int, float)) and interval > 0 else 120
        reference = state.get("last_cycle", state.get("since"))
        if isinstance(reference, (int, float)):
            state["cycle_age_seconds"] = max(0.0, moment - reference)
            state["stale"] = state["cycle_age_seconds"] > bound
    return state


def spawn(root, command):
    with (root / "service.log").open("ab") as log:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                cwd=root, start_new_session=True, close_fds=True, umask=0o077)


def _audit(root, action):
    # Attribute every enable/disable flip: unexplained flapping must be
    # traceable to a caller and time, never a mystery state change.
    with (root / "control.log").open("a") as log:
        log.write(json.dumps(dict(at=time.time(), action=action,
                                  pid=os.getpid(), ppid=os.getppid())) + "\n")


def manage(root, action, launch, interval=None):
    """Serialize competing cron ticks and operator requests through child readiness.

    Every result names ``restarted`` (this call launched the owner) and
    ``verified`` (the observed state matches the action's intent: enabled,
    running and not stale, or disabled after stop), so a scheduled tick's
    output alone proves whether recovery happened. A stale owner is
    reported, never killed and never silently replaced.
    """
    with (root / "control.lock").open("a") as control:
        fcntl.flock(control, fcntl.LOCK_EX)
        if action in ("start", "stop"):
            _audit(root, action)
        if action == "stop":
            _persist(root, False)
            state = status(root, interval)
            return dict(state, restarted=False, verified=not state["enabled"])
        if action == "start":
            if _enabled(root) is False and status(root, interval)["running"]:
                raise ValueError("wait for the current cycle to drain")
            _persist(root, True)
        state = status(root, interval)
        if action == "service-status" or not state["enabled"] or state["running"]:
            verified = bool(state["enabled"] and state["running"] and not state["stale"])
            return dict(state, restarted=False, verified=verified)
        if action not in ("start", "watchdog"):
            raise ValueError("unknown watchdog operation")
        process = launch()
        deadline = time.monotonic() + 10
        while process.poll() is None and time.monotonic() < deadline:
            # Do not contend for the service lock while the child acquires it.
            if _metadata(root).get("pid") == process.pid:
                state = status(root, interval)
                if state["running"] and state["pid"] == process.pid:
                    return dict(state, restarted=True, verified=True)
            time.sleep(0.05)
        raise ValueError("dispatcher startup unconfirmed, check service.log and service-status")


def control(action, path, config, root):
    if action == "restart-proof":
        from .restart_proof import rehearse
        return rehearse(root)
    desk_only(config)
    entry = Path(__file__).resolve().parents[1] / "dispatch.py"
    command = [sys.executable, "-I", str(entry), "--config", str(path.resolve(strict=True)), "serve"]
    interval = config.get("interval", 15)
    return manage(root, action, lambda: spawn(root, command),
                  interval if isinstance(interval, (int, float)) else None)
