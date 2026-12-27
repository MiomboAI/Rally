"""Register staged skills or executables without running a command or installer."""
from __future__ import annotations

import os
import shutil
import stat
import uuid

from .sync_local import directory, fingerprint, relative


def inspect_link(fd, name):
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None, None
    if not stat.S_ISLNK(info.st_mode):
        return "", None
    value = os.readlink(name, dir_fd=fd)
    return fingerprint([info.st_dev, info.st_ino, info.st_ctime_ns, value]), value


def source_info(home, item):
    path = home / relative(item["source"])
    if path.resolve(strict=True) != path:
        raise ValueError("unexpected library link")
    folder = path if item["kind"] == "skill" else path.parent
    while folder != home:
        info = folder.lstat()
        if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
            raise ValueError("untrusted library directory")
        folder = folder.parent
    target = path / "SKILL.md" if item["kind"] == "skill" else path
    info = target.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022
            or info.st_uid not in (0, os.getuid())
            or (item["kind"] == "capability" and not os.access(target, os.X_OK))):
        raise ValueError("invalid local package")
    return str(path), (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def describe(home, item, owned):
    source, stamp = source_info(home, item)
    target, name = relative(item["target"]), item["name"]
    with directory(home, target) as fd:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("untrusted destination")
        digest, current = inspect_link(fd, name)
    token = fingerprint([item, digest, stamp, owned])
    actions = []
    if digest is None:
        state, note = "missing", "Available from the local library."
        if item["kind"] == "capability" and shutil.which(name):
            state, note = "detected", "An external executable is already on PATH."
        else:
            actions.append("install")
    elif not owned or digest != owned:
        state, note = ("attention" if owned else "detected"), "Externally managed or changed locally."
    elif current != source:
        state, note = "update", "A different library revision is selected."
        actions = ["update", "uninstall"]
    else:
        state, note = "registered", "Rally link verified. New sessions can discover it."
        actions = ["uninstall"]
    return dict(state=state, note=note, actions=actions, token=token)


def apply(home, item, owned, action, token):
    row = describe(home, item, owned)
    if action not in row["actions"] or row["token"] != token:
        raise ValueError("stale registration")
    name = item["name"]
    source, _ = source_info(home, item)
    with directory(home, relative(item["target"])) as fd:
        if action == "install":
            os.symlink(source, name, dir_fd=fd)
        else:
            if not owned or inspect_link(fd, name)[0] != owned:
                raise ValueError("registration changed")
            if action == "uninstall":
                os.unlink(name, dir_fd=fd)
                if inspect_link(fd, name)[0] is not None:
                    raise ValueError("removal not confirmed")
                return None
            temp = ".rally-" + uuid.uuid4().hex
            os.symlink(source, temp, dir_fd=fd)
            if inspect_link(fd, name)[0] != owned:
                raise ValueError("registration changed")
            os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        digest, destination = inspect_link(fd, name)
        if not digest or destination != source:
            raise ValueError("link not confirmed")
        return digest
