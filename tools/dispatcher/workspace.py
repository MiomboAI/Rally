"""Provision one linked worktree for a Rally task. Never reuse a personal checkout."""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import subprocess

from .layout import Layout, component


LINK_ONLY = "checkout link is not an approved project mount"


def repository(layout, project, repo=None):
    try:
        shop = layout.workshop(project)
    except FileNotFoundError as exc:
        raise ValueError("canonical clone missing for project") from exc
    choices, skipped_link = [], False
    for entry in shop.iterdir():
        if not component(entry.name) or entry.name == "worktrees" or repo and entry.name != repo:
            continue
        if entry.is_symlink() and f"{project}/{entry.name}" not in layout.mounts:
            # A compatibility link after a rename grants no write access.
            # Never follow it, or infer a new destination from its target.
            if entry.name == (repo or project):
                skipped_link = True
            continue
        if entry.is_dir():
            candidate = layout.directory(project, entry.name)
            marker = candidate / ".git"
            if marker.exists() and stat.S_ISDIR(marker.lstat().st_mode):
                choices.append(candidate)
    if not choices and skipped_link:
        raise ValueError(LINK_ONLY)
    if len(choices) != 1:
        raise ValueError("multiple canonical clones, specify --repo" if choices else "canonical clone missing")
    return choices[0]


def order_path(args):
    identity = args["order_id"]
    if not isinstance(identity, str) or not re.fullmatch("[0-9a-f]{32}", identity):
        raise ValueError("invalid order ID")
    path = Path(args["workspace"])
    if (len(path.parts) < 3 or path != Path.home() / "projects" / path.parts[-3] / "worktrees" / ("order-" + identity)
            or args["branch"] != "lane/" + identity):
        raise ValueError("wrong order workspace")
    return path


def _git(cwd, *command):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *command],
                          cwd=cwd, env=env, capture_output=True, text=True, timeout=25,
                          check=True).stdout.strip()


def base_matches(checkout, expected):
    """The sender can require a specific checkout revision without changing the worker's clone."""
    if not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{40}", expected):
        return False
    try:
        return _git(checkout, "rev-parse", "--verify", "HEAD^{commit}") == expected
    except (OSError, subprocess.SubprocessError):
        return False


def _verify_clone(layout, path, checkout):
    physical = layout.worktree(path)
    common = _git(physical, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if Path(common) != checkout / ".git":
        raise ValueError("workspace linked to wrong clone")


def check_correction(layout, project, identity, checkout):
    """Preparation can create the linked worktree before a later check fails."""
    leaf = "order-" + identity
    try:
        parent = layout.directory(project, "worktrees")
        (parent / leaf).lstat()
    except FileNotFoundError:
        return
    try:
        _verify_clone(layout, layout.root / project / "worktrees" / leaf, checkout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("prepared workspace does not match the requested repository") from exc


def provision(args, *, fresh=False):
    path = order_path(args)
    project = path.parts[-3]
    layout = Layout(Path.home(), args["mounts"])
    repo = args.get("repo")
    checkout = repository(layout, project, repo)
    if "worktrees" not in {key.split("/")[-1] for key in layout.mounts if "/" in key}:
        (layout.workshop(project) / "worktrees").mkdir(mode=0o700, exist_ok=True)
    dest = layout.directory(project, "worktrees") / path.name
    if fresh:
        # Reserve the name exclusively before asking Git to fill the empty directory.
        dest.mkdir(mode=0o700)
    if fresh or (not dest.exists() and not dest.is_symlink()):
        if "base_commit" in args and not base_matches(checkout, args["base_commit"]):
            raise ValueError("project base changed")
        _git(checkout, "worktree", "add", "-b", args["branch"], str(dest), args.get("base_commit", "HEAD"))
    _verify_clone(layout, path, checkout)
