"""Private, opt-in Rally home for an initiator on a managed desktop."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import stat
import sys
import uuid

from . import mailbox

ROSTER = Path(".local/state/rally/config.json")
MODULE = Path("tools/dispatcher/sender_root.py")


def check_root(home):
    if (not home.is_absolute() or home == home.parent or home.resolve(strict=True) != home
            or not str(home).isprintable() or os.getuid() != os.geteuid()):
        raise ValueError("Use an absolute physical directory as the sender root.")
    for parent in reversed(home.parents):
        info = parent.lstat()
        # A root-owned sticky parent protects an already present, owned child.
        sticky = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_mode & 0o022 and not sticky):
            raise ValueError(f"Untrusted ancestor of the sender root at {parent}.")
    info = home.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Use an existing private sender root you own (mode 0700).")


def roster(home):
    """Keep the roster and the original outbox under the same protected root."""
    path = home / ROSTER
    if not os.path.lexists(path):
        return None
    from . import mesh, upgrade
    config = mesh.validate_registry(json.loads(upgrade._read(path)))
    workers = config.get("workers")
    if ("node" in config or not workers or not config["members"].keys() - set(workers)
            or config.get("self") in workers):
        raise ValueError("A sender root needs an initiator-only roster with explicit workers and no local node.")
    return config


def _wrapper(home):
    python = Path(sys.executable).resolve(strict=True)
    if not python.is_absolute() or not str(python).isprintable() or not os.access(python, os.X_OK):
        raise ValueError("Use a stable Python 3.11+ interpreter.")
    return (f"#!/bin/sh\nexport RALLY_SENDER_ROOT={shlex.quote(str(home))}\n"
            f'exec {shlex.quote(str(python))} -I -B -S "$RALLY_SENDER_ROOT/.local/bin/rally" "$@"\n').encode()


def _existing(command, data):
    if not os.path.lexists(command):
        return False
    fd = os.open(command, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o700 or stream.read(len(data) + 1) != data):
            raise ValueError(f"Refusing an unrelated or modified sender command at {command}.")
    return True


def check(home, directory):
    check_root(home)
    for relative in ("bin", ".local", ".local/bin", ".local/state", ".local/state/rally",
                     ".local/state/rally/requests", ".local/share", ".local/share/rally-tools",
                     ".local/share/rally-tools/bin", ".local/share/rally-tools/releases"):
        directory(home / relative)
    roster(home)
    command = home / "bin/rally"
    _existing(command, _wrapper(home))
    return command


def publish(home):
    """Publish the isolated launcher once. Upgrades only switch the usual release pin."""
    command, data = home / "bin/rally", _wrapper(home)
    if _existing(command, data):
        return
    command.parent.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(command.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        staged = ".sender-" + uuid.uuid4().hex
        handle = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o700, dir_fd=fd)
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(handle)
        mailbox._rename_new(fd, staged, command.name)
        os.fsync(fd)
    finally:
        os.close(fd)


def activate(home, entry):
    """Validate the receipt, entry and both pins before importing home-dependent modules."""
    import install
    import release
    if (not sys.flags.isolated or not sys.flags.no_site or mailbox.local_project(Path.home())
            or mailbox.local_project(home)):
        raise ValueError("Run the private sender command outside a confined project.")
    check_root(home)
    os.environ["HOME"] = str(home)
    command = check(home, install.directory)
    base = home / ".local/share/rally-tools"
    link, releases = base / "bin/rally", base / "releases"
    alias = home / ".local/bin/rally"
    release.verify_record(base / release.INSTALL_RECORD)
    if (not _existing(command, _wrapper(home)) or entry != alias
            or install.existing(alias, releases, alias_for=link) != link
            or install.existing(link, releases) != entry.resolve(strict=True)):
        raise ValueError("The managed sender command or release pin changed.")
    from . import verify_local
    if verify_local.cli_revision(home) != Path(__file__).resolve().parents[2].name:
        raise ValueError("The private sender release could not be verified.")
