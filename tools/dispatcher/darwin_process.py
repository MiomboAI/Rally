"""Native resource readback and passive accounting. Never signal a process."""
from __future__ import annotations

import os
import resource
import subprocess
import time

from . import desktop


def snapshot():
    """Read numeric metadata for this UID only. Exclude the short-lived sampler."""
    with subprocess.Popen(["/bin/ps", "-x", "-U", str(os.geteuid()), "-o", "pid=,ppid=,rss="],
                          stdout=subprocess.PIPE, text=True) as ps:
        output, _ = ps.communicate()
        rows = {}
        for line in output.splitlines():
            pid, parent, rss = map(int, line.split())
            if pid <= 0 or parent < 0 or rss < 0 or pid in rows:
                raise ValueError("invalid worker process sample")
            rows[pid] = (parent, rss * 1024)
        if ps.returncode or os.getpid() not in rows:
            raise ValueError("worker census unavailable")
        rows.pop(ps.pid, None)
        return rows


def limits(rows):
    """The child checks a UID-wide count at fork. Leave capacity for the desktop."""
    headroom = desktop.LIMITS["processes"]
    ceiling = len(rows) + headroom
    soft, hard = resource.getrlimit(resource.RLIMIT_NPROC)
    if not rows or any(n != resource.RLIM_INFINITY and n < ceiling + headroom for n in (soft, hard)):
        raise ValueError("insufficient desktop process headroom")
    return dict(desktop.LIMITS, uid_processes=len(rows), processes=ceiling)


class Monitor:
    def __init__(self, shared):
        rows = snapshot()
        self.limits = limits(rows) if shared else desktop.LIMITS
        self.pane = os.getsid(0)
        if self.pane != os.getpid():
            raise ValueError("expected a private pane session leader")

    def pending(self, rows):
        # The watcher leads the new pane's POSIX session. This also identifies
        # orphaned grandchildren without counting concurrent sibling lanes.
        members = set()
        for pid in list(rows):
            if pid == self.pane:
                continue
            try:
                if os.getsid(pid) == self.pane:
                    members.add(pid)
            except ProcessLookupError:
                # The process exited between the two observations.
                rows.pop(pid)
        # Don't report a quiet exit if a sampled descendant left the pane.
        if any(parent == self.pane or parent in members
               for pid, (parent, _) in rows.items() if pid not in members and pid != self.pane):
            raise ValueError("cannot verify native descendant")
        return members

    def drain(self, child):
        peak, quiet = 0, 0
        while quiet < 2:
            code = child.poll()
            try:
                rows = snapshot()
                pending = self.pending(rows)
            except (OSError, ValueError):
                # Keep the pane open for the workload. Leave the reservation
                # unresolved if we cannot establish a quiet exit.
                child.wait()
                raise
            peak = max(peak, sum(rows[pid][1] for pid in pending))
            quiet = quiet + 1 if code is not None and not pending else 0
            if quiet < 2:
                time.sleep(1)
        return dict(code=code, peak_bytes=peak, empty=True, ended=time.time())
