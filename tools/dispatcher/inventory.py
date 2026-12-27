"""Metadata-only home review and bounded Git discovery. Never prune or repair."""
from __future__ import annotations

from pathlib import Path
import os
import re
import stat
import subprocess
import time

from . import layout
from .sync_local import fingerprint


def _report(policy):
    layout.validate(policy)
    return dict(at=time.time(), declaration=fingerprint(policy), errors=[])


def _kind(mode):
    for test, label in ((stat.S_ISDIR, "directory"), (stat.S_ISREG, "file"),
                        (stat.S_ISLNK, "link"), (stat.S_ISSOCK, "socket")):
        if test(mode):
            return label
    return "special"


def _skills_only(path):
    """Inspect names only. Never open, resolve or enumerate the registrations."""
    try:
        mode = (path / "skills").lstat().st_mode
    except FileNotFoundError:
        return False
    return stat.S_ISDIR(mode) and all(p.name == "skills" for p in path.iterdir())


def home(directory, policy):
    report = dict(_report(policy), visible=0, strays=[], skill_roots=[])
    allowed = layout.RESERVED.union(policy.get("native", ()))
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        report["errors"].append("home unreadable")
        return report
    for entry in entries:
        hidden = entry.name.startswith(".")
        if not hidden:
            report["visible"] += 1
        if entry.name in allowed:
            continue
        try:
            kind = _kind(entry.lstat().st_mode)
            if not hidden:
                report["strays"].append(dict(name=entry.name, kind=kind))
            elif kind == "directory" and _skills_only(entry):
                report["skill_roots"].append(entry.name)
        except OSError:
            report["errors"].append("cannot inspect home entry " + entry.name)
    return report


def _worktrees(clone, key, output):
    data = output("git", "--no-optional-locks", "-C", str(clone), "worktree", "list", "--porcelain", "-z")
    if not data.endswith("\0\0"):
        raise ValueError("incomplete Git listing")
    primary, *records = data[:-2].split("\0\0")
    if primary.split("\0", 1)[0] != "worktree " + str(clone):
        raise ValueError("wrong primary checkout")
    for record in records:
        field, *flags = record.split("\0")
        path = Path(field.removeprefix("worktree "))
        if not field.startswith("worktree ") or not path.is_absolute() or ".." in path.parts:
            raise ValueError("invalid worktree path")
        prunable = any(item == "prunable" or item.startswith("prunable ") for item in flags)
        locked = any(item == "locked" or item.startswith("locked ") for item in flags)
        try:
            info = path.lstat()
        except FileNotFoundError:
            info = None
        exists = info is not None and stat.S_ISDIR(info.st_mode)
        marker = False
        if exists:
            try:
                marker = stat.S_ISREG((path / ".git").lstat().st_mode)
            except FileNotFoundError:
                pass
        yield dict(path=str(path), repository=key, missing=not exists, prunable=prunable,
                   locked=locked, invalid_marker=exists and not marker,
                   disposition="review" if prunable or not marker else "observe",
                   age_days=(time.time() - info.st_mtime) // 86400 if exists else None)


def _destination(directory, key, output):
    """Propose a basename from local Git metadata. Never return a URL or access the remote."""
    try:
        origin = output("git", "--no-optional-locks", "-C", str(directory),
                        "config", "--local", "--get", "remote.origin.url").strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"hold": "verify repository name"}
    match = re.fullmatch(r"(?:(?:https://|ssh://(?:git@)?)[\w.-]+(?:[:]\d+)?/|git@[\w.-]+:)"
                         r"(?:[A-Za-z0-9_.-]+/)+([A-Za-z0-9][A-Za-z0-9_.-]*)/?", origin)
    if not match:
        return {"hold": "verify repository name"}
    name = match[1].removesuffix(".git")
    if not name or name.casefold() in {"worktrees", "agents.md", "reports"}:
        return {"hold": "reserved workshop name"}
    try:
        (directory / name).lstat()
    except FileNotFoundError:
        return {"candidate": key + "/" + name}
    except OSError:
        return {"hold": "cannot verify destination"}
    return {"hold": "destination occupied"}


class _Projects:
    """Inspect projects and their direct children, isolating failures per entry."""

    def __init__(self, root, policy, output, plan):
        self.layout = layout.Layout(root.parent, policy.get("mounts", {}))
        self.report = dict(_report(policy), repositories=[], worktrees=[], misplaced=[])
        self.pending = set(self.layout.mounts)
        self.links = policy.get("links", {})
        self.pending_links = set(self.links)
        self.output = output
        self.plan = plan

    def scan(self, parent, *parts):
        try:
            entries = sorted(parent.iterdir())
        except OSError:
            self.report["errors"].append("cannot list " + ("/".join(parts) or "projects"))
            return
        for entry in entries:
            if entry.name == ".git":
                continue
            key = "/".join((*parts, entry.name))
            try:
                if key in self.links:
                    self.pending_links.discard(key)
                    if not entry.is_symlink() or os.readlink(entry) != self.links[key]:
                        self.report["errors"].append("declared link differs at " + key)
                    continue
                mode = entry.lstat().st_mode
                if not (stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
                    continue
                directory = self.layout.directory(*parts, entry.name)
                self.pending.discard(key)
                self.inspect(directory, key, not parts)
                if not parts:
                    self.scan(directory, entry.name)
            except (OSError, ValueError, RuntimeError) as exc:
                self.report["errors"].append(f"cannot verify {key} ({type(exc).__name__})")

    def inspect(self, directory, key, at_root):
        try:
            mode = (directory / ".git").lstat().st_mode
        except FileNotFoundError:
            if not at_root and key in self.layout.mounts and directory.name != "worktrees":
                self.report["errors"].append("mounted clone missing Git metadata at " + key)
            return
        if not stat.S_ISDIR(mode):
            self.report["errors"].append("unexpected Git marker at " + key)
            return
        if at_root:
            self.report["misplaced"].append(key)
        try:
            rows = list(_worktrees(directory, key, self.output))
        except (OSError, ValueError, subprocess.SubprocessError):
            self.report["errors"].append("incomplete Git inventory for " + key)
            return
        repo = dict(path=key, linked=len(rows))
        if at_root and self.plan:
            repo.update(_destination(directory, key, self.output))
        self.report["repositories"].append(repo)
        self.report["worktrees"].extend(rows)


def projects(root, policy, output, *, plan=False):
    scan = _Projects(root, policy, output, plan)
    try:
        if root != scan.layout.directory():
            raise ValueError("unexpected projects root")
    except (OSError, ValueError, RuntimeError):
        scan.report["errors"].append("projects unreadable or redirected")
        return scan.report
    scan.scan(root)
    for key in sorted(scan.pending):
        scan.report["errors"].append("declared mount unavailable " + key)
    for key in sorted(scan.pending_links):
        scan.report["errors"].append("declared link unavailable " + key)
    return scan.report
