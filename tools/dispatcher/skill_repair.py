"""Explicit adoption of an existing, content-matched bundled Rally skill."""
from __future__ import annotations

import grp
import os
from pathlib import Path
import pwd
import stat

from . import (bundled_skill, inventory_discovery, inventory_links, inventory_store,
               sync_local, verify_local)


class Blocked(ValueError):
    """A safe explanation for the local operator."""


def _private_group(gid):
    user = pwd.getpwuid(os.getuid())
    group = grp.getgrgid(gid)
    return (gid == user.pw_gid and group.gr_name == user.pw_name
            and not set(group.gr_mem) - {user.pw_name}
            and not any(p.pw_uid != user.pw_uid and p.pw_gid == gid for p in pwd.getpwall())
            and not any(g.gr_gid == gid and g != group for g in grp.getgrall()))


def _stamp(fd, secure):
    info = os.fstat(fd)
    mode = stat.S_IMODE(info.st_mode)
    if (info.st_uid != os.getuid() or mode & 0o7002
            or any("acl" in name for name in os.listxattr(fd))):
        raise Blocked("directory ownership, mode or access policy requires manual review")
    if mode & stat.S_IWGRP:
        if not _private_group(info.st_gid):
            raise Blocked("group has other members or could not be verified as private")
        if not secure:
            raise Blocked("review removal of group write with --secure-directories")
    return dict(device=info.st_dev, inode=info.st_ino, uid=info.st_uid, gid=info.st_gid,
                mode=mode, changed=info.st_ctime_ns if mode & stat.S_IWGRP else None)


def _bundle(home, node, directory):
    release, source, marker = verify_local.release_skill(home, node)
    if release != verify_local.cli_revision(home):
        raise Blocked("align the installed CLI and launcher before adopting skills")
    _, targets = bundled_skill._follow(node.get("sync", {}), source)
    if directory not in bundled_skill.eligible_targets(home, targets):
        raise Blocked("a custom declaration or catalog entry manages this directory")
    with sync_local.directory(home, Path(source), trusted=True) as fd:
        if os.listdir(fd) != ["SKILL.md"]:
            raise Blocked("unexpected files in the bundled skill")
    return source, marker


def _inspect(home, node, harness, secure):
    directory = inventory_discovery.SKILL_ROOTS[harness]
    target = Path(directory)
    chain, changes = {}, []
    for depth in range(1, len(target.parts) + 1):
        part = Path(*target.parts[:depth])
        with sync_local.directory(home, part) as fd:
            stamp = _stamp(fd, secure)
        chain[str(part)] = stamp
        mode = stamp["mode"]
        if mode & stat.S_IWGRP:
            changes.append(dict(path=str(part), before=format(mode, "04o"),
                                after=format(mode & ~stat.S_IWGRP, "04o")))
    with sync_local.directory(home, target) as fd:
        info = os.stat("rally", dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISLNK(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise Blocked("expected a single owner-controlled Rally link")
        digest, current = inventory_links.inspect_link(fd, "rally")
    old = Path(current)
    if (not old.is_absolute() or not old.is_relative_to(home)
            or not bundled_skill.PUBLISHED.fullmatch(str(old.relative_to(home)))
            or current != str(home / bundled_skill._source(home, old.parents[2]))):
        raise Blocked("expected a direct link to a published release")
    source, marker = _bundle(home, node, directory)
    with sync_local.directory(home, old.relative_to(home), trusted=True) as fd:
        if os.listdir(fd) != ["SKILL.md"] or verify_local.marker(home, old.relative_to(home)) != marker:
            raise Blocked("skill contents differ from the installed release")
    prior = inventory_store.owners(home).get((directory, "rally"))
    item = dict(kind="skill", name="rally", target=directory, source=source)
    action = "adopt" if prior != digest else ("update" if current != str(home / source) else "secure")
    change = dict(harness=harness, action=action, previous=old.parents[2].name,
                  release=Path(source).parents[2].name, directories=changes)
    return dict(change=change, item=item, chain=chain, prior=prior, digest=digest, marker=marker)


def preview(home, name, node, keys, secure_directories):
    actions, skipped = [], []
    for harness in keys or sorted(inventory_discovery.SKILL_ROOTS):
        try:
            action = _inspect(home, node, harness, secure_directories)
            change = action["change"]
            if change["action"] == "secure" and not change["directories"]:
                if keys:
                    skipped.append(dict(id=harness, reason="already registered"))
                continue
            actions.append(action)
        except Blocked as exc:
            skipped.append(dict(id=harness, reason=str(exc)))
        except FileNotFoundError:
            if keys or os.path.lexists(home / inventory_discovery.SKILL_ROOTS[harness] / "rally"):
                skipped.append(dict(id=harness, reason="missing link or release"))
        except verify_local.ERRORS:
            skipped.append(dict(id=harness, reason="could not verify an existing bundled skill link"))
    return actions, skipped


def _secure(home, node, expected):
    harness = expected["change"]["harness"]
    pending = expected["change"]["directories"]
    while pending:
        directory = pending[0]
        path = directory["path"]
        with sync_local.directory(home, Path(path)) as fd:
            stamp = _stamp(fd, True)
            if stamp != expected["chain"][path]:
                raise ValueError("directory changed")
            mode = stamp["mode"] & ~stat.S_IWGRP
            os.fchmod(fd, mode)
            expected["chain"][path] = dict(stamp, mode=mode, changed=None)
        pending.pop(0)
        if _inspect(home, node, harness, bool(pending)) != expected:
            raise ValueError("registration changed")


def perform(home, name, node, action):
    change, item = action["change"], action["item"]
    harness = change["harness"]
    directory = item["target"]

    def adopt():
        fresh = _inspect(home, node, harness, bool(change["directories"]))
        if fresh != action:
            raise ValueError("stale registration")
        _secure(home, node, fresh)
        digest = action["digest"]
        row = inventory_links.describe(home, item, digest)
        if row["state"] == "update":
            digest = inventory_links.apply(home, item, digest, "update", row["token"])
        if (_bundle(home, node, directory) != (item["source"], action["marker"])
                or inventory_links.describe(home, item, digest)["state"] != "registered"
                or inventory_store.owners(home).get((directory, "rally")) != action["prior"]):
            raise ValueError("could not confirm registration")
        return directory, "rally", digest, "Owner verified the bundled Rally skill."

    if not bundled_skill._record(home, harness, change["action"], adopt):
        raise ValueError("registration interrupted")
    owned = inventory_store.owners(home).get((directory, "rally"))
    if inventory_links.describe(home, item, owned)["state"] != "registered":
        raise ValueError("ownership changed")
    return "registered"
