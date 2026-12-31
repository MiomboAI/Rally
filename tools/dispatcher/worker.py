"""Short worker operations. Agent starts always use the recorded launcher."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

if not __package__:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dispatcher"
from . import checkpoint, currency, desktop, inventory, mailbox, observations, packets, permit, scope, scratch, sync_local
from .workspace import base_matches, provision
from .worktree_git import PrivateGit, location
from .layout import Layout


def session_present(session):
    if not session or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+._-]{0,127}", session):
        return None
    try:
        return session in observations.sessions()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None  # A failed census cannot prove that a session is absent.


def status(run, session=None):
    scope.unit(run)
    path = scope.STATE / run / "status.json"
    present = session_present(session)
    if not path.exists():
        folder = permit.directory(run)
        return {"run": run, "unknown": "no worker evidence",
                "admitted": (folder / "claimed.json").is_file(),
                "entered": permit.entered(run), "session_present": present,
                "scope_populated": scope.populated(run, None) if present is False else None}
    result = json.loads(path.read_text())
    if result["run"] != run or result["unit"] not in scope.unit_names(run):
        raise ValueError("scope identity mismatch")
    result["session_present"] = present
    if result.get("cgroup") or present is False:
        result["scope_populated"] = scope.populated(run, result.get("cgroup"))
    execution = path.parent / "execution.json"
    if execution.exists():
        result["exec_verified"] = json.loads(execution.read_text()) == dict(run=run, exec_verified=True)
    return result


def execute(op, args):
    native = args.get("native")
    desktop.check_operation(platform.system(), op, native)
    if native:
        from . import darwin
        marker = darwin.authorize(native)
        if op in desktop.NATIVE_OPS:
            if op == "status":
                return darwin.status(native, args["run"])
            if op == "verify":
                return darwin.verify(native, compile_check=True)
            if op == "verify-workspace" and args.get("settings", {}).get("persistent"):
                return dict(verified=False, reason="ordered persistence cannot be verified on native desktop")
            if op == "prepare":
                darwin.validate_workspace(args)
    if "mailbox_uid" in args and (op != "exchange" or args["mailbox_uid"] != os.geteuid()):
        raise ValueError("wrong mailbox account")
    if op == "exchange":
        result = mailbox.exchange(Path.home(), args)
        if "mailbox_uid" in args:
            result["mailbox_uid"] = os.geteuid()
        return result
    if op == "upgrade-harness":
        return currency.update(args)
    if op == "import-input":
        return packets.install(args["run"], args["digest"], sys.stdin.buffer.read(packets.WIRE_LIMIT + 1))
    if op.startswith("proof-"):
        from .fixture import operation
        return operation(op, args)
    if op == "probe":
        if native:
            slots = desktop.native_slots(args)
            report = observations.probe(args.get("capabilities"), private_sessions=darwin.occupied(),
                                        private_slots=slots, search_path=darwin.native_app.search_path(
                                            args.get("capabilities"), darwin.seatbelt.PATH))
            report["native_slots"] = slots
            report.update(darwin.verify(native))
        else:
            report = observations.probe(args.get("capabilities"))
        policy = args.get("filesystem", {})
        report["projects_root"] = str(Path.home() / "projects")
        report["home"] = inventory.home(Path.home(), policy)
        if args.get("inventory"):
            report["projects"] = inventory.projects(Path.home() / "projects", policy, observations.output)
        report["sync"] = sync_local.inspect(Path.home(), args.get("sync", {}))
        return report
    if op in ("sync-inspect", "sync-repair"):
        if args["worker"] != platform.node():
            raise ValueError("wrong repair target")
        if op == "sync-inspect":
            return sync_local.inspect(Path.home(), args["sync"])
        return sync_local.repair(Path.home(), args["sync"], args["actions"])
    if op == "hygiene":
        if args.get("worker", platform.node()) != platform.node():
            raise ValueError("wrong hygiene target")
        return observations.hygiene(Path.home() / "projects", args.get("filesystem", {}),
                                    plan=args.get("plan") is True,
                                    private_sessions=darwin.occupied() if native else None)
    if op == "verify-workspace":
        if args["worker"] != platform.node():
            raise ValueError("wrong worker for workspace verification")
        try:
            if "settings" in args:
                binary = darwin.executable(permit.ADAPTERS[args["settings"]["harness"]]) if native else None
                permit.verify_modes(args["settings"], args["version"], binary)
            if native:
                result = darwin.verify_workspace(args, marker)
            else:
                if args.get("order_id"):
                    provision(args)
                result = permit.verify_workspace(args["workspace"], args["branch"], args.get("mounts", {}))
            if not native and args.get("scope") == "worktree":
                workspace = Path(args["workspace"])
                physical = Layout(Path.home(), args.get("mounts", {})).worktree(workspace)
                root = location(Path.home(), workspace.parts[-3], workspace.name)
                try:
                    PrivateGit(root, physical).prepare(Path.home())
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    detail = str(exc) if type(exc) is ValueError else type(exc).__name__
                    return dict(verified=False, reason="ordered private Git state unavailable: " + detail)
                result["scope"] = "worktree"
                if args.get("capture_changes"):
                    if "continuation_head" in args:
                        from .change_set import Inspector
                        view = Inspector(root, physical, args["branch"], args.get("base_commit"))
                        view.verify_continuation(args["continuation_head"], args["continuation_dirty"])
                        result["continuation_head"] = args["continuation_head"]
                    if "base_commit" in args:
                        binding = json.loads((root / "binding.json").read_text())
                        if binding["base"] != args["base_commit"]:
                            return dict(verified=False, reason="ordered project base changed")
                    result["capture_changes"] = True
            if "base_commit" in args:
                if native or not base_matches(Path(args["workspace"]), args["base_commit"]):
                    return dict(verified=False, reason="ordered project base changed")
                result["base_commit"] = args["base_commit"]
            if "settings" in args:
                result["settings"] = args["settings"]
            return result
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            if "settings" not in args:
                raise
            if isinstance(exc, FileNotFoundError):
                return dict(verified=False, reason="ordered workspace is missing on this machine")
            if isinstance(exc, subprocess.CalledProcessError):
                return dict(verified=False, reason=f"ordered workspace operation failed with exit {exc.returncode}")
            if native and isinstance(exc, (OSError, subprocess.SubprocessError)):
                return dict(verified=False, reason="ordered native workspace operation failed: " + type(exc).__name__)
            if native and not str(exc).startswith(("multiple canonical", "canonical clone", "wrong branch")):
                return dict(verified=False, reason="ordered native workspace: " + str(exc).split(" at /")[0][:150])
            return dict(verified=False, reason=str(exc).split(" at /")[0][:200])
    if op == "prepare":
        return permit.prepare(args)
    if op == "status":
        run = args["run"]
        result = status(run, args.get("session"))
        if not result.get("unknown"):
            folder = permit.directory(run)
            result["admitted"] = (folder / "claimed.json").is_file()
            result["entered"] = permit.entered(run)
            if result["entered"]:
                entry = json.loads((folder / "entered.json").read_text())
                result["verification"] = entry.get("verification")
                if (entry.get("verification") or {}).get("settings", {}).get("persistent"):
                    request = json.loads((folder / "approved.json").read_text())
                    result["saved"] = permit.saved_thread(Path.home(), request, entry["at"])
                if args.get("collect"):
                    try:
                        result["output"] = packets.result(run)
                    except packets.InvalidReturn as exc:
                        # Preserve scope and lifecycle evidence for this run and its peers.
                        result["output_error"] = str(exc)
            if args.get("proof") and result["entered"]:
                request = json.loads((folder / "approved.json").read_text())
                checkout = Layout(Path.home(), request.get("mounts", {})).worktree(request["workspace"])
                answer = checkout / (".rally-answer-" + run)
                if not answer.is_file():
                    answer = checkout / (".fh-answer-" + run)
                if answer.is_file() and not answer.is_symlink() and answer.stat().st_size <= 8:
                    result["answer"] = 42 if answer.read_bytes().strip() == b"42" else None
        return result
    if op == "verify":
        return scope.verify(scope.STATE)
    if op in ("snapshot", "export", "restore"):
        layout = Layout(Path.home(), args.get("mounts", {}))
        workspace = layout.worktree(args["workspace"])
        task, paths, oid = args["task"], args["files"], args.get("oid")
        if op == "snapshot":
            return {"oid": checkpoint.snapshot(workspace, workspace, task, paths, oid)}
        if op == "export":
            return checkpoint.export(workspace, task, oid)
        scope.unit(args["run"])
        project = Path(args["workspace"]).parts[-3]
        shop = layout.workshop(project)
        target = shop / ".rally-recovery" / args["run"]
        if not (shop / ".rally-recovery").exists() and (shop / ".fh-recovery").exists():
            target = shop / ".fh-recovery" / args["run"]
        if target.resolve() != target:
            raise ValueError("redirected recovery directory")
        checkpoint.restore(scope.STATE / "vault.git", target, task, oid, paths,
                           sys.stdin.buffer.read(2 * checkpoint.LIMIT + 1))
        return {"restored": oid}
    raise ValueError("unknown operation")


if __name__ == "__main__":
    os.umask(0o077)
    args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    # Confine cwd changes to this single-operation process, never the desk threads.
    if sys.argv[1] == "exchange":
        # No subprocess, temporary directory or cleanup on a requesting desktop.
        os.chdir(Path(__file__).resolve().parent)
        result = execute(sys.argv[1], args)
    elif platform.system() == "Darwin":
        desktop.check_operation("Darwin", sys.argv[1], args.get("native"))
        if args.get("native"):
            from . import darwin
            darwin.authorize(args["native"])  # Before creating even a scratch directory.
        directory, overrides = scratch.desktop(Path.home())
        os.chdir(directory)
        os.environ.update(overrides)
        result = execute(sys.argv[1], args)
    else:
        with scratch.private() as (directory, overrides):
            os.chdir(directory)
            os.environ.update(overrides)
            result = execute(sys.argv[1], args)
    if isinstance(result, bytes) and args.get("text_output"):
        result = {"bundle": base64.b64encode(result).decode()}
    if isinstance(result, bytes):
        sys.stdout.buffer.write(result)
    else:
        print(json.dumps(result))
