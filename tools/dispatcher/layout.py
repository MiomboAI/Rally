"""One interpretation of a worker's private filesystem declaration.

Logical paths are stable across a placement. A physical path is usable only
after checking each component against the desk's exact volume bindings.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat

if __package__.startswith("tools."):
    from ..rally_adapters import SLUG
else:
    from rally_adapters import SLUG


RESERVED = frozenset({"AGENTS.md", "capabilities", "projects"})


def component(name):
    return (isinstance(name, str) and name.isprintable() and name.strip() == name
            and name not in ("", ".", "..") and "/" not in name and "\\" not in name)


def validate(policy):
    if not isinstance(policy, dict) or policy.keys() - {"native", "mounts", "links"}:
        raise ValueError("invalid filesystem declaration")
    names = policy.get("native", [])
    if (not isinstance(names, list) or not all(component(n) and set(n).isdisjoint("*?[]") for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("expected distinct, exact native home names")
    links = policy.get("links", {})
    if not isinstance(links, dict):
        raise ValueError("expected a declared link map")
    for key, target in links.items():
        if not isinstance(key, str) or not isinstance(target, str):
            raise ValueError("expected a project path and exact link target")
        parts = key.split("/")
        if (len(parts) > 2 or not SLUG.fullmatch(parts[0])
                or len(parts) == 2 and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]*", parts[1])
                or not target.isprintable() or target.strip() != target or not target
                or ".." in Path(target).parts or set(target).intersection("*?[]")):
            raise ValueError("invalid declared link")
    mounts = policy.get("mounts", {})
    if not isinstance(mounts, dict):
        raise ValueError("expected a filesystem mount map")
    for key, target in mounts.items():
        if not isinstance(key, str) or not isinstance(target, str):
            raise ValueError("expected a project path and absolute volume directory")
        parts = key.split("/")
        if (len(parts) > 2 or not SLUG.fullmatch(parts[0])
                or len(parts) == 2 and (parts[0] in mounts or
                                        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]*", parts[1]))):
            raise ValueError("invalid or overlapping project mount")
        path = Path(target)
        if (not target.isprintable() or path.anchor != "/" or str(path) != target
                or ".." in path.parts or path.parts[-len(parts)-1:] != ("projects", *parts)):
            raise ValueError("expected an absolute volume path ending in projects/" + key)


    for key in links:
        if key in mounts or key.split("/")[0] in mounts:
            raise ValueError("declared link overlaps a mount")


def target_paths(workspace, mounts):
    """Possible Git spellings of an approved target, without resolving on the desk."""
    parts = Path(workspace).parts
    if len(parts) < 4 or parts[-2] != "worktrees":
        return set()
    project, kind, name = parts[-3:]
    paths = {workspace}
    if project in mounts:
        paths.add(str(Path(mounts[project]) / kind / name))
    if f"{project}/{kind}" in mounts:
        paths.add(str(Path(mounts[f"{project}/{kind}"]) / name))
    return paths


def project_mounts(mounts, project):
    """Pass only the current project's reviewed bindings to an admission."""
    return {k: v for k, v in mounts.items() if k.split("/")[0] == project}


class Layout:
    def __init__(self, home, mounts=None):
        self.home = Path(home)
        self.root = self.home / "projects"
        self.mounts = {} if mounts is None else mounts
        validate({"mounts": self.mounts})

    def directory(self, *parts):
        """Open no files through a link until its exact destination is approved."""
        current = self.root
        if current.resolve(strict=True) != current or not current.is_dir():
            raise ValueError("expected a real projects root")
        for i, part in enumerate(parts):
            if not component(part):
                raise ValueError("invalid path component")
            current = current / part
            target = self.mounts.get("/".join(parts[:i + 1]))
            if target is not None:
                if not current.is_symlink() or os.readlink(current) != target:
                    raise ValueError("volume link differs from declaration")
                current = Path(target)
                if current.is_relative_to(self.home) or current.resolve(strict=True) != current:
                    raise ValueError("expected an external physical volume directory")
            if not stat.S_ISDIR(current.lstat().st_mode):
                raise ValueError("unexpected link or non-directory in project path")
        return current

    def workshop(self, project):
        if not isinstance(project, str) or not SLUG.fullmatch(project):
            raise ValueError("invalid project slug")
        return self.directory(project)

    def worktree(self, workspace):
        path = Path(workspace)
        parts = path.relative_to(self.root).parts
        if (str(path) != str(workspace) or len(parts) != 3 or not SLUG.fullmatch(parts[0])
                or parts[1] != "worktrees" or parts[2].startswith("-")):
            raise ValueError("expected a linked project worktree")
        resolved = self.directory(*parts)
        if not stat.S_ISREG((resolved / ".git").lstat().st_mode):
            raise ValueError("expected a regular worktree marker")
        return resolved

    def volumes(self, project):
        """Only a worktrees directory or a real clone may extend the project grant."""
        volumes = []
        for key in project_mounts(self.mounts, project):
            if "/" in key:
                volume = self.directory(*key.split("/"))
                if volume.name != "worktrees" and not stat.S_ISDIR((volume / ".git").lstat().st_mode):
                    raise ValueError("expected a mounted project clone")
                volumes.append(volume)
        return volumes
