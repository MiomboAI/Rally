"""Local, passive activity evidence for verified attempts. No terminal contents."""
from __future__ import annotations

from contextlib import suppress
import re
import sqlite3
import subprocess
import time

from . import scope, terminal

# A terminal update is only an observation. Busy computation can be silent.
ERRORS = (OSError, KeyError, ValueError, TypeError, IndexError, AttributeError, RuntimeError,
          OverflowError, StopIteration, subprocess.SubprocessError, sqlite3.Error)
FORMAT = "#{session_name}|#{pane_pid}|#{pane_dead}|#{window_panes}|#{session_windows}|#{window_activity}"
MAX_AGE = 120


def _linux():
    # One bounded census, independent of the number of desks and dashboard tabs.
    data = terminal.tmux("list-panes", "-a", "-F", FORMAT)
    panes = {}
    for line in data.splitlines():
        match = re.fullmatch(rb"([a-z0-9-]{1,128})\|([1-9][0-9]*)\|0\|1\|1\|([0-9]{1,12})", line)
        if match:
            name = match[1].decode("ascii")
            panes[name] = None if name in panes else (match[2].decode("ascii"), int(match[3]))
    return panes


def _usage(pid, run):
    # Read the CPU total only for the worker's exact supervised cgroup.
    with suppress(*ERRORS):
        for child in terminal.children(pid):
            group = scope.group(child)
            if (group.name in scope.unit_names(run) and group.is_relative_to(scope.CGROUPS)
                    and group.resolve(strict=True) == group):
                return int(dict(line.split() for line in (group / "cpu.stat").read_text().splitlines())["usage_usec"])


def _mac(store, task, generation, remaining):
    from . import darwin_terminal
    prefix, _, target, expected, verify = darwin_terminal.attachment(store, task, generation)
    # This is a metadata read on an existing socket. Never open a terminal client.
    command = [*prefix, "display-message", "-p", "-t", target, terminal.IDENTITY + "|#{window_activity}"]
    raw = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=remaining,
                         check=True, text=True).stdout.strip()
    identity, at = raw.split("|")
    verify()
    if identity != expected:
        raise ValueError("terminal identity changed")
    return int(at)


def point(now, started, last, usage=None, previous=None):
    if not 0 < int(started) <= last <= now + 1:
        return None
    last = min(last, now)
    signal, baseline = "terminal", now
    if previous and 0 < now - previous["observed"] <= MAX_AGE:
        elapsed = now - previous["baseline"]
        if (type(usage) is int and type(previous["usage"]) is int
                and usage >= previous["usage"] and 0 < elapsed <= MAX_AGE):
            # Keep a baseline through early wakeups. Average at least 5% of
            # one logical CPU over at least five seconds to call it activity.
            if elapsed < 5:
                baseline, usage = previous["baseline"], previous["usage"]
            elif usage - previous["usage"] >= elapsed * 50_000:
                last, signal = now, "cpu"
        if previous["last"] > last:
            last, signal = previous["last"], previous["signal"]
    return dict(last=last, observed=now, signal=signal, usage=usage, baseline=baseline)


def observe(store, worker, system, previous, ttl):
    """Refresh in memory once per cycle. A failed probe drops prior observations."""
    found = {}
    with suppress(*ERRORS):
        rows = store.rows("""SELECT a.run,a.task,a.generation,a.started,a.session,a.mib
             FROM attempt a JOIN task t ON a.task=t.id AND a.generation=t.generation
             WHERE a.machine=? AND a.finished IS NULL AND t.state='running'
             AND json_extract(t.why,'$.verification.confined')=1""", worker)
        if not rows or system not in ("Linux", "Darwin"):
            return found
        deadline = time.monotonic() + 2
        panes = _linux() if system == "Linux" else {}
        for row in rows:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            with suppress(*ERRORS):
                run, task, generation = row["run"], row["task"], row["generation"]
                usage = None
                if system == "Linux":
                    session, recorded, mib = terminal.active(store, task, generation)
                    if run != recorded or session != row["session"] or not panes.get(session):
                        continue
                    pid, last = panes[session]
                    if not terminal.supervised(pid, run, mib):
                        continue
                    usage = _usage(pid, run)
                else:
                    last = _mac(store, task, generation, remaining)
                sample = point(store.clock(), row["started"], last, usage, previous.get(run))
                if sample:
                    found[run] = dict(sample, expires=sample["observed"] + min(MAX_AGE, ttl))
    return found
