"""Share a live placement decision between new automatic coding steps."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
import stat
import threading
import time

from . import batch_plan, mailbox, mesh, preflight


def _new(fd, key):
    # The outbox owns delivery from the first intent, including older senders
    # that wrote .order first. Never replan or delay a recovery.
    for suffix in ("intent", "order", "route", "accepted", "complete", "withdraw", "withdrawn"):
        try:
            os.stat(f"{key}.{suffix}", dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        return False
    return True


@contextmanager
def _locked(fd, flow, flags):
    # Use the immutable approval as a per-workflow lock. A crash releases
    # the lock without a new state file or any change to the saved routes.
    lock = os.open(flow + ".workflow", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        info = os.fstat(lock)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError("expected a private workflow")
        fcntl.flock(lock, flags)
        yield
    finally:
        os.close(lock)


def placing(fd, flow):
    """Let the outbox recover an unbound order as soon as its first sender leaves."""
    if isinstance(flow, str) and mailbox.KEY.fullmatch(flow):
        try:
            with _locked(fd, flow, fcntl.LOCK_SH | fcntl.LOCK_NB):
                pass
        except BlockingIOError:
            return True
        except FileNotFoundError:
            pass  # Standalone orders may have a workflow label, too.
    return False


@contextmanager
def start(fd, data):
    plan = data["plan"]
    roots = [data["keys"][s["id"]] for s in plan["steps"] if not s.get("after")]
    if len(roots) < 2 or "target" in plan or data["resume"]:
        yield None
        return
    # Concurrent starts must not see a partly published batch and win a
    # second root's route with an independent single-worker decision.
    with _locked(fd, data["workflow"], fcntl.LOCK_EX):
        keys = [key for key in roots if _new(fd, key)]
        if len(keys) > 1:
            yield Batch(keys)
            return
    yield None


class Batch:
    def __init__(self, keys):
        self.keys = keys
        self.lock = threading.Lock()
        self.proposals = None

    def candidates(self, key, load, order, floor_mib):
        """Use the first live load query, then recheck each choice on its own query."""
        if key not in self.keys or order.get("target"):
            return load
        try:
            # Workflow validation requires independent roots to be coding
            # steps with identical resources. Exclude private instructions.
            labels = {k: v for k, v in order.items() if k in batch_plan.FIELDS}
            report = preflight.assess(load, labels, floor_mib)
            with self.lock:
                if self.proposals is None:
                    self.proposals = {}
                    jobs = {k: (labels, report, load) for k in self.keys}
                    self.proposals = batch_plan.compare(jobs)["jobs"]
                proposal = self.proposals.get(key)
            # Do not feed a now-expired ready reading back to single-order
            # ranking. Busy workers still support ordinary queue delivery.
            now = time.time()
            live = dict(load)
            for name, worker in report["workers"].items():
                if not worker["ready"]:
                    continue
                if not batch_plan.capacity([load[name]], labels, report, now):
                    live[name] = dict(state="unknown", blocker="stale or missing probe")
                elif proposal and name == proposal["worker"] and worker["mib"] == proposal["mib"]:
                    return {name: load[name]}
            return live
        except (AttributeError, *mesh.ERRORS):
            # The ordinary sender still assesses this exact load and order.
            return load
