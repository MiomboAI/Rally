"""Local terminal access for an authenticated Rally operator."""
from __future__ import annotations

from contextlib import nullcontext
import json
from pathlib import Path
import platform
import re
import sqlite3
import subprocess

from . import desktop, mailbox, permit, scope


KEYS = frozenset(("Enter", "Tab", "BSpace", "Delete", "Left", "Right", "Up", "Down",
                  "Home", "End", "Escape", "PageUp", "PageDown"))
HISTORY = 120
SCREEN_LIMIT = 128 * 1024
PROC = Path("/proc")
# Reject dead panes, copy mode, disabled input, extra panes/windows and
# synchronized input. A pane ID alone can be reused after a server restart.
IDENTITY = ("#{session_name}_#{pid}_#{pane_id}_#{pane_pid}_#{pane_dead}_#{pane_in_mode}_"
            "#{pane_input_off}_#{window_panes}_#{session_windows}_#{synchronize-panes}")
GEOMETRY = "#{pane_width} #{pane_height} #{cursor_x} #{cursor_y} #{cursor_flag}"


class Unavailable(ValueError):
    """Public errors must never include terminal contents, input, paths or commands."""


def validate(body):
    required = {"action", "task", "generation"}
    if (not isinstance(body, dict) or set(body) not in (required, required | {"text"}, required | {"key"})
            or body["action"] != "terminal" or not isinstance(body["task"], str)
            or not mailbox.KEY.fullmatch(body["task"]) or type(body["generation"]) is not int
            or not 0 < body["generation"] < 2**63):
        raise Unavailable("expected a Rally task ID and its current generation")
    if "key" in body and (not isinstance(body["key"], str) or body["key"] not in KEYS):
        raise Unavailable("unsupported terminal key")
    if "text" in body:
        text = body["text"]
        if (not isinstance(text, str) or not 0 < len(text) <= 4096 or not text.isprintable()
                or len(text.encode()) > 4096):
            raise Unavailable("expected up to 4096 UTF-8 bytes of printable terminal text")


def recorded(store, task, generation, system):
    rows = store.rows("""SELECT a.session,a.run,a.sample,a.mib,a.machine,t.job,t.why,h.request
        FROM task t JOIN attempt a ON a.task=t.id AND a.generation=t.generation
        JOIN forwarded f ON f.run=a.run LEFT JOIN handoff h ON h.run=a.run
        WHERE t.id=? AND t.generation=? AND t.state='running' AND a.finished IS NULL
        AND NOT EXISTS (SELECT 1 FROM draining WHERE run=a.run)""", task, generation)
    if not rows:
        raise Unavailable("no active recorded Rally attempt for this task and generation")
    row, = rows
    return check_record(row, task, generation, system)


def check_record(row, task, generation, system):
    """Check identity and confinement after the caller enforces its own lifecycle predicate."""
    job = json.loads(row["job"])
    verification = json.loads(row["why"]).get("verification") or {}
    execution = {"Linux": "supervised process", "Darwin": "native launcher"}[system]
    if desktop.reservation(row).get("os") != system:
        raise Unavailable("recorded terminal belongs to a different platform")
    if (job.get("order_id") != task or not job.get("request_origin", {}).get("source")
            or verification.get("confined") is not True or verification.get("execution") != execution
            or verification.get("scope") != job.get("scope") or job.get("scope") not in ("read-only", "worktree")
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,95}", job["project"])
            or row["session"] != f'{job["project"]}-{task[:12]}-g{generation}'):
        raise Unavailable("terminal requires a verified, confined Rally order")
    return row, job, verification


def active(store, task, generation):
    row, _, _ = recorded(store, task, generation, "Linux")
    return row["session"], row["run"], row["mib"]


def children(pid):
    return (PROC / pid / "task" / pid / "children").read_text().split()


def supervised(pid, run, mib):
    """The pane starts scope.py watch, which supervises scope.py inside and its workload."""
    scope.unit(run)
    folder = scope.STATE / run
    status = json.loads((folder / "status.json").read_text())
    status.update(admitted=(permit.directory(run) / "claimed.json").is_file(), entered=permit.entered(run))
    if (status.get("ended") or status.get("failure") or not scope.matches(status, run, mib)
            or scope.populated(run, status["cgroup"]) is not True
            or json.loads((folder / "execution.json").read_text()) != dict(run=run, exec_verified=True)):
        return False
    # Read only the identifying prefix. Never inspect a harness's arguments or environment.
    with (PROC / pid / "cmdline").open("rb") as stream:
        args = stream.read(4096).split(b"\x00", 6)
    if (len(args) != 7 or args[1] != b"-I" or not args[2].endswith(b"/tools/dispatcher/scope.py")
            or args[3:6] != [b"watch", run.encode(), str(mib).encode()]):
        return False
    group = Path(status["cgroup"])
    return any(scope.group(child) == group and any(scope.group(p) == group for p in children(child))
               for child in children(pid))


def tmux(*args, data=None):
    # Never start a server, attach a client, change a selection or use shared paste buffers.
    return subprocess.run(["tmux", "-N", *args], input=data, capture_output=True,
                          check=True, timeout=2).stdout


def pane(session, run, mib):
    target, identity, _ = checked_pane(session, run, mib)
    return target, identity


def checked_pane(session, run, mib, *, detached=False):
    """Resolve the exact pane and supervisor without entering a session."""
    fmt = IDENTITY + ("_#{session_attached}" if detached else "")
    identity = tmux("display-message", "-p", "-t", "=" + session + ":", fmt).decode().strip()
    pattern = re.escape(session) + r"_[1-9][0-9]*_(%[0-9]+)_([1-9][0-9]*)_0_0_0_1_1_0"
    match = re.fullmatch(pattern + ("_0" if detached else ""), identity)
    if not match or not supervised(match[2], run, mib):
        raise Unavailable("could not verify the active Rally pane and its confined workload")
    return match[1], identity, match[2]


def interact(body, target, identity):
    # -F evaluates a format inside tmux. Recheck the entire identity there
    # immediately before sending to the exact pane. Only hex byte tokens or
    # fixed key names enter this grammar. No user input goes into process argv.
    commands = [f"if-shell -F -t {target} '#{{==:{IDENTITY},{identity}}}' {{"]
    if "text" in body:
        commands.append(f"send-keys -H -t {target} " + body["text"].encode().hex(" "))
    if "key" in body:
        commands.append(f"send-keys -t {target} " + body["key"])
    commands.extend([f"display-message -p -t {target} '{GEOMETRY}'",
                     f"capture-pane -p -t {target} -S -{HISTORY}", "}", ""])
    output = tmux("source-file", "-", data="\n".join(commands).encode())
    header, separator, data = output.partition(b"\n")
    if not separator or not re.fullmatch(rb"[0-9]+ [0-9]+ [0-9]+ [0-9]+ [01]", header):
        raise Unavailable("terminal changed during the request, refresh before sending input")
    cols, rows, x, y, visible = map(int, header.split())
    screen = data.removesuffix(b"\n")[-SCREEN_LIMIT:].decode(errors="replace")
    return dict(screen="".join(c for c in screen if c == "\n" or c.isprintable()),
                cols=cols, rows=rows, cursor_x=x, cursor_y=y, cursor_visible=bool(visible))


def exchange(store, body):
    """Serialize input with cancellation and generation changes, and never replay an uncertain send."""
    validate(body)
    if platform.system() != "Linux":
        raise Unavailable("interactive Rally terminals require a Linux worker")
    sending = "text" in body or "key" in body
    try:
        with store.write() if sending else nullcontext():
            task, generation = body["task"], body["generation"]
            attempt = active(store, task, generation)
            target, identity = pane(*attempt)
            result = interact(body, target, identity)
            if not sending and active(store, task, generation) != attempt:
                raise Unavailable("Rally attempt changed during screen capture")
            return result
    except Unavailable:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, StopIteration,
            sqlite3.Error, subprocess.SubprocessError):
        raise Unavailable("terminal unavailable, refresh to check the current screen before sending input") from None
