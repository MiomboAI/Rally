"""Explicit local owner actions. No repair opcode is accepted by a receiver."""
from __future__ import annotations

from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import platform
import pwd
import re
import stat

from . import bundled_skill, inventory_discovery, mailbox, mesh, sync_local

MAX_SELECTION = 256


def arguments(sub):
    group = sub.add_parser("repair", allow_abbrev=False,
                           help="preview owner-only repairs on this Linux worker")
    kinds = group.add_subparsers(dest="kind", required=True)
    reviews = kinds.add_parser("reviews", allow_abbrev=False,
                               help="request a graceful exit from detached cancelled Pi reviews")
    reviews.add_argument("--task", action="append", dest="selected", metavar="ID",
                         help="limit to an exact task ID (repeatable)")
    skills = kinds.add_parser("skills", allow_abbrev=False,
                              help="adopt existing verified links to the bundled Rally skill")
    skills.add_argument("--harness", action="append", dest="selected",
                        choices=sorted(inventory_discovery.SKILL_ROOTS),
                        help="limit to a standard skill directory (repeatable)")
    skills.add_argument("--secure-directories", action="store_true",
                        help="include removal of group write on eligible private-group directories")
    for command in (reviews, skills):
        command.add_argument("--apply", metavar="PLAN",
                             help="apply an unchanged preview on this worker with the same options")
        command.add_argument("--human", action="store_true", help="show changes and skipped entries")


def _private(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o077):
        raise ValueError("expected a private local Rally file")
    return info.st_dev, info.st_ino


def private_file(path):
    return _private(path.lstat())


def _lock(fd, stack):
    # The login watcher locks the directory for its entire lifetime. Another
    # collector locks the roster. Repairs must contend only with repairs.
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    lock = os.open("repair.lock", flags, 0o600, dir_fd=fd)
    stack.callback(os.close, lock)
    info = os.fstat(lock)
    identity = _private(info)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError("another owner repair is in progress, preview again when it finishes") from None
    if info.st_size or identity != _private(os.stat("repair.lock", dir_fd=fd, follow_symlinks=False)):
        raise ValueError("unexpected local repair lock")


def owner(home, path):
    uid = os.getuid()
    if (platform.system() != "Linux" or uid != os.geteuid() or mailbox.local_project(home)
            or str(home) != pwd.getpwuid(uid).pw_dir or path != home / ".local/state/rally/config.json"
            or not bundled_skill._private_state(home)):
        raise ValueError("repair requires the unconfined Linux worker owner and default private roster")
    private_file(path)
    config = mesh.registry(path)
    node = config.get("node", {})
    if ("self" in config or node.get("role") != "worker" or node.get("os") != "Linux"):
        raise ValueError("repair requires a local Linux worker")
    network = mesh.Mesh(config)
    if network.name not in network.workers:
        raise ValueError("this device is not an enrolled worker")
    return network.name, node, config["members"][network.name]


def execute(home, path, *, kind, selected=None, secure_directories=False, apply=None):
    from . import review_repair, skill_repair
    handler = {"reviews": review_repair, "skills": skill_repair}[kind]
    keys = sorted(selected or [])
    if (len(keys) > MAX_SELECTION or len(set(keys)) != len(keys)
            or (kind == "reviews" and (secure_directories or any(not mailbox.KEY.fullmatch(k) for k in keys)))
            or (kind == "skills" and any(k not in inventory_discovery.SKILL_ROOTS for k in keys))):
        raise ValueError("use distinct exact selectors, at most 256 per preview")
    if apply is not None and not re.fullmatch("[0-9a-f]{64}", apply):
        raise ValueError("supply the complete plan from a fresh local preview")
    with sync_local.directory(home, Path(".local/state/rally"), trusted=True) as fd, ExitStack() as stack:
        name, node, device = owner(home, path)
        if apply is not None:
            _lock(fd, stack)
        actions, skipped = handler.preview(home, name, node, keys, secure_directories)
        # Never let an explicit selection silently become a smaller batch.
        plan = None
        if actions and not (keys and skipped):
            plan = sync_local.fingerprint(["owner-v1", device, name, os.getuid(), node.get("launcher"),
                                           kind, keys, secure_directories, actions])
        result = dict(worker=name, kind=kind, preview=apply is None, plan=plan, skipped=skipped,
                      changes=[dict(a["change"]) for a in actions])
        if apply is not None:
            if apply != plan:
                raise ValueError("repair plan changed or ineligible, preview again on this worker")
            for action, change in zip(actions, result["changes"]):
                try:
                    if owner(home, path) != (name, node, device):
                        raise ValueError("worker changed")
                    change["result"] = handler.perform(home, name, node, action)
                except (*mesh.ERRORS, AttributeError, IndexError, StopIteration):
                    change["result"] = "unconfirmed"
                    result["error"] = "Repair interrupted. Inspect current state before any further action."
                    break
        return result


def render(result):
    mode = "Preview" if result["preview"] else "Repair results"
    lines = [f"{mode} on {result['worker']}"]
    for entry in result["changes"]:
        status = entry.get("result", "eligible" if result["preview"] else "skipped")
        if "task" in entry:
            label = f"{entry['task']}  {entry['session']}  {entry['model']}  request graceful Pi exit"
        else:
            label = (f"{entry['harness']}  {entry['action']} Rally skill  "
                     f"{entry['previous'][:9]} -> {entry['release'][:9]}")
            for folder in entry["directories"]:
                lines.append(f"  {folder['path']}  {folder['before']} -> {folder['after']}")
        lines.append(f"{label}  {status}")
    for item in result["skipped"]:
        lines.append(f"{item['id']}  skipped  {item['reason']}")
    if not result["changes"]:
        lines.append("No eligible changes.")
    if result["preview"] and result["plan"]:
        lines.append("Repeat with the same options and --apply " + result["plan"])
    if "error" in result:
        lines.append(result["error"])
    return "\n".join(lines)


def run(path, *, human, **options):
    result = execute(Path.home(), path, **options)
    print(render(result) if human else json.dumps(result, indent=2))
    return int("error" in result or bool(options.get("selected") and result["skipped"]))
