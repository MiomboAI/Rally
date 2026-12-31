"""Audit, stage a detached candidate or fast-forward through registered helpers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shlex
import subprocess
import time
import uuid

from . import desktop, wire
from .scope import atomic


def targets(node, revision):
    worker = Path(node["worker"])
    suffix = Path("projects/rally/Rally/tools/dispatcher/worker.py")
    if not worker.is_absolute() or ".." in worker.parts or worker.parts[-6:] != suffix.parts:
        raise ValueError("expected a canonical worker path")
    home = worker.parents[5]
    release = home / ".local/share/rally-tools/releases" / revision / "rally-run"
    return worker.parents[2], str(release) if node["os"] == "Linux" or desktop.enabled(node) else None


def candidate(checkout, revision):
    return checkout.parent / "worktrees" / ("Rally+candidate-" + revision)


def validate_branch(branch):
    if (not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}", branch)
            or ".." in branch or any(not part or part.startswith(".") or part.endswith((".", ".lock"))
                                    for part in branch.split("/"))):
        raise ValueError("expected a simple branch name")


def command(node, identity, revision, checkout, apply, stage):
    # The old checkout might predate the verifier. Check route, branch and
    # installation before fetching. Refuse non-ancestors in either direction.
    system = node["os"]
    if system not in ("Linux", "Darwin") or not identity:
        raise ValueError("unknown platform or identity")
    checks = [
        f'test "$(uname -n)" = {shlex.quote(identity)}',
        f'test "$(uname -s)" = {system}',
        'cd "$HOME/projects/rally/Rally"',
        f'test "$(pwd -P)" = {shlex.quote(str(checkout))}',
        "test -d .git && test ! -L .git",
        "export GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0",
        'test "$(git branch --show-current)" = main',
        'clean=$(git status --porcelain --untracked-files=normal) && test -z "$clean"',
    ]
    if desktop.enabled(node):
        checks.insert(2, f'test "$(id -u)" = {node["native"]["worker_uid"]}')
    if (apply or stage) and (system == "Linux" or desktop.enabled(node)):
        if desktop.enabled(node) and desktop.existing_user(node["native"]):
            checks.append('test -f "$HOME/.local/share/rally-tools/native.json"')
        else:
            checks.append('{ test -f "$HOME/.local/share/rally-tools/tools/rally_run.py" || '
                          'test -f "$HOME/.local/share/rally-tools/tools/fh_run.py" || '
                          'test -f "$HOME/.local/share/rally-tools/installation.json"; }')
    if stage:
        ref = "refs/heads/" + stage
        path = candidate(checkout, revision)
        quoted = shlex.quote(str(path))
        checks.extend([
            f"git check-ref-format {ref}",
            f"git fetch --quiet --no-tags --no-prune --no-recurse-submodules origin {ref}",
            f'test "$(git rev-parse --verify FETCH_HEAD)" = {revision}',
            f"test ! -L {shlex.quote(str(path.parent))} && test ! -L {quoted}",
            f"{{ test -e {quoted} || git worktree add --quiet --detach {quoted} {revision}; }}",
            f'cd {quoted} && test "$(pwd -P)" = {quoted}',
            'test -f .git && test ! -L .git && test -z "$(git branch --show-current)"',
            'common=$(git rev-parse --git-common-dir)',
            f'test "$(cd "$common" && pwd -P)" = {shlex.quote(str(checkout / ".git"))}',
            'clean=$(git status --porcelain --untracked-files=normal) && test -z "$clean"',
        ])
    elif apply:
        checks.extend([
            "git fetch --quiet --no-tags --no-prune --no-auto-maintenance --no-recurse-submodules origin main",
            f"git merge-base --is-ancestor {revision} FETCH_HEAD",
            f"git merge-base --is-ancestor HEAD {revision}",
        ])
        if system == "Darwin":
            # Renames also remove a path. Treat them as a deletion and an
            # addition, except the verified fh- -> rally- rename set:
            # each legacy deletion is allowed only when its rally-
            # destination exists in the target revision.
            pairs = [("templates/fh-lane.scope.in", "templates/rally-lane.scope.in")]
            pairs += [(f"tools/fh_{name}.py", f"tools/rally_{name}.py")
                      for name in ("adapters", "policy", "run", "sandbox", "session_identity")]
            excludes = " ".join(f"':(exclude){old}'" for old, _ in pairs)
            guards = " && ".join(
                f"{{ ! git cat-file -e HEAD:{old} 2>/dev/null || "
                f"git cat-file -e {revision}:{new}; }}" for old, new in pairs)
            checks.append(f"git diff --quiet --no-renames --diff-filter=DT HEAD {revision} -- . {excludes}")
            checks.append(guards)
        checks.append(f"git -c merge.autostash=false merge --ff-only --no-overwrite-ignore --quiet {revision} >/dev/null")
    mode = " --stage" if stage else " --apply" if apply else ""
    if desktop.enabled(node):
        mode += " --native " + shlex.quote(json.dumps(node["native"], separators=(",", ":")))
    checks.extend([f'test "$(git rev-parse HEAD)" = {revision}',
                   "git diff --quiet HEAD -- tools templates/rally-lane.scope.in templates/fh-lane.scope.in",
                   f'test "$(git hash-object tools/release.py)" = "$(git rev-parse {revision}:tools/release.py)"',
                   f"python3 -I -B tools/release.py {revision}{mode}"])
    return " && ".join(checks)


def audit(name, node, revision, apply, stage):
    identity = node.get("worker_name", name)
    checkout, launcher = targets(node, revision)
    line = command(node, identity, revision, checkout, apply, stage)
    worker = str(candidate(checkout, revision) / "tools/dispatcher/worker.py") if stage else node["worker"]
    helper = node["helper"]
    if (not isinstance(helper, list) or not helper or not all(isinstance(item, str) and item for item in helper)
            or "\n" in line or "\r" in line):
        raise ValueError("missing guarded route")
    if node.get("protocol") == "run":
        data = wire.framed(helper, line, 120)
    elif node.get("protocol", "argv") == "argv":
        data = wire.invoke([*helper, line], timeout=120)
    else:
        raise ValueError("unsupported helper protocol")
    return verify(json.loads(data), node, identity, revision, worker, launcher, not apply and not stage)


def verify(report, node, identity, revision, worker, launcher, selected):
    if (not isinstance(report, dict) or report.get("ok") is not True or report.get("worker_name") != identity
            or report.get("os") != node["os"] or report.get("revision") != revision
            or report.get("launcher") != launcher or report.get("worker") != worker
            or type(report.get("files")) is not int or report["files"] < 3
            or not re.fullmatch("[0-9a-f]{40}", report.get("tree", ""))):
        raise ValueError("unverified worker or release")
    if selected and launcher and node.get("launcher") not in (
            launcher, str(Path(launcher).parent / "fh-run")):
        raise ValueError("configured launcher does not match the release")
    return {k: report[k] for k in ("ok", "worker_name", "os", "revision", "tree", "worker", "launcher", "files")}


def run(config, revision, apply=False, *, stage=None):
    if stage is not None:
        validate_branch(stage)
        if apply:
            raise ValueError("choose staging or a main update")
    if not re.fullmatch("[0-9a-f]{40}", revision) or type(apply) is not bool:
        raise ValueError("supply the full reviewed commit hash")
    nodes = config["nodes"]
    identities = [node.get("worker_name", name) for name, node in nodes.items()]
    if not nodes or len(set(identities)) != len(nodes) or config["desk_name"] in identities:
        raise ValueError("need distinct registered workers outside the desk")

    def observe(name):
        try:
            return audit(name, nodes[name], revision, apply, stage)
        except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
            # Helper exceptions may include private argv. Only expose local validation messages.
            return dict(ok=False, error=str(exc) if type(exc) is ValueError else type(exc).__name__)

    with ThreadPoolExecutor(max_workers=4) as workers:
        rows = dict(zip(nodes, workers.map(observe, nodes)))
    verified = all(row["ok"] for row in rows.values()) and len({row["tree"] for row in rows.values()}) == 1
    report = dict(verified=verified, revision=revision, apply=apply, at=time.time(), nodes=rows)
    if stage:
        report["stage"] = stage
    path = Path(config["state"]) / f"rollout-{uuid.uuid4().hex}.json"
    atomic(path, report)
    return dict(report, evidence=str(path))


def candidate_config(config, report, store):
    """Select only a fully verified candidate."""
    if store.active() or store.queue():
        raise ValueError("drain previous work before selecting a candidate")
    revision = report["revision"]
    validate_branch(report["stage"])
    if (not re.fullmatch("[0-9a-f]{40}", revision) or report["verified"] is not True or report["apply"] is not False
            or config["nodes"].keys() != report["nodes"].keys()
            or len({row["tree"] for row in report["nodes"].values()}) != 1):
        raise ValueError("expected verified staging evidence")
    nodes = {}
    for name, node in config["nodes"].items():
        checkout, launcher = targets(node, revision)
        worker = str(candidate(checkout, revision) / "tools/dispatcher/worker.py")
        verify(report["nodes"][name], node, node.get("worker_name", name), revision, worker, launcher, False)
        nodes[name] = dict(node, worker=worker, launcher=launcher)
    return dict(config, nodes=nodes)
