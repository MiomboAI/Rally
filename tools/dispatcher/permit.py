"""One-use worker handoff between the recorded order and confined harness."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import time

from . import scope, trust
from .layout import Layout
if __package__.startswith("tools."):
    from ..rally_adapters import ADAPTERS, dispatch_command, verify_support, saved_thread
else:
    from rally_adapters import ADAPTERS, dispatch_command, verify_support, saved_thread


def verify_modes(settings, version, binary=None):
    harness = settings["harness"]
    path = binary or shutil.which(ADAPTERS[harness])
    if not path or not Path(path).is_absolute():
        raise ValueError("missing harness executable")
    try:
        observed = subprocess.run([path, "--version"], text=True, capture_output=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("installed harness failed version probe: " + type(exc).__name__) from exc
    if (observed.stdout or observed.stderr).strip().splitlines()[:1] != [version]:
        raise ValueError("harness changed after version check")
    verify_support(path, settings)
    return settings


def verification(request, argv):
    if "settings" not in request:
        return None
    separator = argv.index("--")
    command = argv[separator + 1:]
    options = request["settings"]
    expected = dispatch_command(dict(options, resume_id=request.get("resume_id")), bool(request.get("resume_id")))
    if command[1:-2] != expected[1:] or command[-2] != "--":
        raise ValueError("actual harness flags differ from order")
    if not request.get("native"):
        scopes = [argv[i + 1] for i in range(separator) if argv[i] == "--scope"]
        if scopes != [request["scope"]]:
            raise ValueError("actual confinement differs from order")
    return {k: request[k] for k in ("settings", "scope", "version", "input_digest")}


def digest(argv):
    return hashlib.sha256(json.dumps(list(argv), separators=(",", ":")).encode()).hexdigest()


def directory(run):
    scope.unit(run)
    return scope.STATE / "admission" / run


def publish(handle, data):
    json.dump(data, handle, allow_nan=False)
    handle.flush()
    os.fsync(handle.fileno())


def write_once(path, data):
    with path.open("x") as handle:
        publish(handle, data)


def check_workspace(request, cwd):
    logical = Path(request["workspace"])
    layout = Layout(Path.home(), request.get("mounts", {}))
    resolved = layout.worktree(request["workspace"])
    # tmux and getcwd see the physical directory on mounted volumes.
    if cwd not in (logical, resolved):
        raise ValueError("wrong workspace")
    layout.volumes(logical.parts[-3])  # validate ancillary grants before claiming
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        branch = subprocess.check_output(["git", "-C", resolved, "branch", "--show-current"],
                                         text=True, timeout=10, env=env).strip()
    except subprocess.SubprocessError as exc:
        raise ValueError("cannot verify branch") from exc
    if branch != request["branch"]:
        raise ValueError(
            f"wrong branch: expected {request['branch']!r}, "
            f"checkout is {branch or 'detached HEAD'!r} at {cwd}")
    return resolved


def verify_workspace(workspace, branch, mounts=None):
    """Pre-claim check: the target checkout is on the declared branch."""
    bindings = {} if mounts is None else mounts
    check_workspace(dict(workspace=workspace, branch=branch, mounts=bindings), Path(workspace))
    return dict(verified=True, workspace=workspace, branch=branch, mounts=bindings)


def check_window(request, run):
    if (request["run"] != run or request["worker"] != platform.node()
            or not 0 < request["expires"] - time.time() <= 120):
        raise ValueError("wrong worker or expired admission")


def prepare(request):
    run = request["run"]
    directory_path = directory(run)
    check_window(request, run)
    resolved = check_workspace(request, Path(request["workspace"]))
    # Seed the harness folder-trust decision for this exact authorized
    # workspace before publishing admission, so a fresh checkout never
    # stops the unattended lane at a trust dialog. A malformed store or an
    # explicit operator distrust refuses preparation instead of launching
    # into a prompt nobody will answer. Admissions from a desk that does
    # not name the harness (pre-trust-seeding revision) skip seeding.
    harness = request.get("harness")
    seeded = None
    if harness and platform.system() != "Darwin":
        seeded = trust.seed(Path.home(), harness, resolved, logical=request["workspace"])
    directory_path.mkdir(mode=0o700, exist_ok=False, parents=True)
    write_once(directory_path / "approved.json", request)
    return {"prepared": run, "trust": seeded}


def consume(run, argv, workspace):
    folder = directory(run)
    request = json.loads((folder / "approved.json").read_text())
    check_window(request, run)
    if request["digest"] != digest(argv):
        raise ValueError("no matching dispatcher admission")
    check_workspace(request, workspace)
    write_once(folder / "claimed.json", {"at": time.time()})
    return request.get("mounts", {})


def workload(argv):
    """Bind the actual executable file and search path for its interpreter and subprocesses."""
    command = argv[argv.index("--") + 1:]
    if not command or not Path(command[0]).is_absolute():
        raise ValueError("missing absolute harness path")
    binary = Path(command[0])
    stat = binary.stat()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("missing harness executable")
    return {"digest": digest(argv), "path": digest([os.environ["PATH"]]),
            "binary": [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]}


def bind(run, argv):
    folder = directory(run)
    if not (folder / "claimed.json").is_file():
        raise ValueError("unclaimed launch")
    request = json.loads((folder / "approved.json").read_text())
    if verification(request, argv):
        verify_modes(request["settings"], request["version"], argv[argv.index("--") + 1])
    write_once(folder / "sandbox.json", workload(argv))


@contextmanager
def enter(run, argv):
    folder = directory(run)
    if scope.group().name != scope.unit(run):
        raise ValueError("outside assigned scope")
    if json.loads((folder / "sandbox.json").read_text()) != workload(argv):
        raise ValueError("unapproved workload")
    request = json.loads((folder / "approved.json").read_text())
    check_workspace(request, Path.cwd())
    check_window(request, run)
    evidence = verification(request, argv)
    # Open once before Landlock. Only a successful confinement and write-denial
    # probe can publish a receipt. Close this descriptor before the workload.
    with (folder / "entered.json").open("x") as handle:
        yield request.get("mounts", {})
        publish(handle, {"run": run, "at": time.time(), "confined": True, "verification": evidence})


def entered(run):
    try:
        receipt = json.loads((directory(run) / "entered.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return False  # A failed or in-progress entry can leave an empty or partial file.
    return isinstance(receipt, dict) and receipt.get("run") == run and receipt.get("confined") is True
