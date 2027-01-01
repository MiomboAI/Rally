"""Bounded, shared worker reads for the dashboard's active view only."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
import threading
import time

from . import mesh


FIRST_PAINT = 0.35
MAX_READS = 32


class ReadMesh(mesh.Mesh):
    """Share the initial local identity lookup within one snapshot only."""

    def __init__(self, config, timeout):
        super().__init__(config, timeout)
        self._identity_lock = threading.Lock()
        self._identity_error = None

    @property
    def name(self):
        # cached_property can compute concurrently on Python 3.12+. Keep the
        # normal destination identity check on every new connection.
        with self._identity_lock:
            if self._identity_error:
                raise ValueError(self._identity_error)
            try:
                return super().name
            except mesh.ERRORS as exc:
                self._identity_error = str(exc)[:200] or "Local identity lookup failed"
                raise


@dataclass(frozen=True)
class Observation:
    completed: float
    received: float
    row: dict


def observe(network, name, message):
    # Timestamp completion, not submission. A slow read may finish after a refresh.
    try:
        row = network.query(name, message)
        for task in row.get("tasks", []):
            if not isinstance(task.get("id"), str) or type(task.get("created")) not in (int, float):
                raise ValueError
    except Exception:
        # An unexpected reply must not poison this future on subsequent polls.
        row = dict(machine=name, role="worker", unreachable=True, reason="Invalid worker response")
    return Observation(time.monotonic(), time.time(), row)


class Activity:
    """Adapt one dashboard poll to the normal client's gather API.

    The caller serializes refreshes across tabs. Load and list run concurrently
    with independent sets of futures. Only the active view uses this object.
    """
    def __init__(self, interval):
        self.interval = interval
        self.pool = ThreadPoolExecutor(max_workers=MAX_READS, thread_name_prefix="dashboard")
        self.calls = {"load": {}, "list": {}}
        self.last = {"load": {}, "list": {}}
        self.expires = float("inf")
        self.waiting = {"load": set(), "list": set()}
        self.next_refresh = 0

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)

    def unchanged(self, collect=False):
        """Reuse partial output only until a read finishes or a new refresh is due."""
        deadline = self.expires if collect else min(self.next_refresh, self.expires)
        return time.monotonic() < deadline and not any(
            self.calls[action][name].done()
            for action, names in self.waiting.items() for name in names)

    def begin(self, network, collect=False):
        self.network = network
        now = time.monotonic()
        # A paused tab can finish a slow poll without starting the next one.
        self.refresh = not any(self.waiting.values()) or (not collect and now >= self.next_refresh)
        if self.refresh:
            self.next_refresh = now + self.interval
        self.expires = float("inf")
        self.deadline = now + FIRST_PAINT if self.refresh else now
        return self

    def gather(self, message):
        action = message["body"]["action"]
        calls, waiting = self.calls[action], self.waiting[action]
        if self.refresh:
            for name in self.network.members:
                if name not in self.network.workers:
                    continue
                previous = calls.get(name)
                if previous is not None:
                    if not previous.done():
                        continue
                    # Even at the shortest interval, publish late arrivals once
                    # before refreshing them. Discard old replies after idle tabs.
                    if name in waiting and time.monotonic() - previous.result().completed < self.interval:
                        continue
                calls[name] = self.pool.submit(observe, self.network, name, message)

        wait(calls.values(), timeout=max(0, self.deadline - time.monotonic()))
        reports = {}
        waiting.clear()
        for name in self.network.members:
            if name not in self.network.workers:
                reports[name] = self.network.query(name, message)
            elif calls[name].done():
                # The client may annotate failures and add a dated observation.
                latest = calls[name].result()
                self.last[action][name] = latest
                reports[name] = dict(latest.row)
            else:
                waiting.add(name)
                reports[name] = dict(machine=name, role="worker", unreachable=True,
                                     reason="Waiting for a response")
        return reports

    def annotate(self, data, *, public_machine, public_task):
        """Add recent observations only after live processing and its disk cache."""
        if not any(self.waiting.values()):
            return
        data["refreshing"] = sorted(self.waiting["load"] | self.waiting["list"])
        failed = {name for name, fields in data["unavailable"].items()
                  if any(name not in self.waiting["list" if field == "tasks" else "load"] for field in fields)}
        now = time.monotonic()
        for action, pending in self.waiting.items():
            for name in pending:
                if action == "load":
                    row = data["machines"][name]
                    row.pop("unreachable", None)
                    row["state"] = "checking"
                last = self.last[action].get(name)
                if last is None:
                    continue
                # One previous observation per worker and field. Allow one
                # second for the browser's collection poll at short intervals.
                expires = last.completed + 2 * self.interval + 1
                if last.row.get("unreachable"):
                    expires += self.network.timeout
                if now >= expires:
                    del self.last[action][name]
                    continue
                self.expires = min(self.expires, expires)
                if last.row.get("unreachable"):
                    # A failed peer remains offline while a retry is pending.
                    failed.add(name)
                    field = "tasks" if action == "list" else "load"
                    reason = last.row["reason"]
                    data["unavailable"][name][field] = "Retrying after " + reason
                    if action == "load":
                        row.update(state="offline", unreachable=True, reason=reason, stale_at=last.received)
                elif action == "load":
                    row = public_machine(dict(last.row, stale_at=last.received))
                    row.pop("terminal_stream", None)
                    row["stale_at"] = last.received
                    data["machines"][name] = row
                else:
                    data["tasks"].extend(dict(public_task(dict(task, stale_at=last.received)), stale_at=last.received)
                                         for task in last.row["tasks"])
        data["failed"] = sorted(failed)
        data["tasks"].sort(key=lambda t: (t["created"], t["id"]), reverse=True)
