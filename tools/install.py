#!/usr/bin/env python3
"""Install a verified Rally CLI for this user without starting services."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import uuid

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import release


def source(rollback, *, checkout=ROOT):
    if sys.version_info < (3, 11) or platform.system() not in ("Linux", "Darwin"):
        raise ValueError("Use Python 3.11+ on Linux or macOS.")
    if not (checkout / ".git").exists() or not shutil.which("git"):
        raise ValueError("Install from a Git checkout with git on PATH. For a preview use tools/rally dashboard --demo.")
    for name in list(os.environ):
        if name.startswith("GIT_"):
            del os.environ[name]
    os.environ.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1")
    os.chdir(checkout)
    head = release.git("rev-parse", "HEAD").decode().strip()
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("Expected a Git checkout with a full commit ID.")
    changes = release.git("status", "--porcelain", "--untracked-files=normal", "--", "tools", str(release.SCOPE))
    if changes:
        first = changes.decode(errors="replace").splitlines()[0]
        raise ValueError(f"Local changes ({first}). Install from a clean revision.")
    files = release.manifest(head)
    release.verify(checkout, files)
    if rollback is not None:
        if not re.fullmatch("[0-9a-f]{40}", rollback):
            raise ValueError("Use the full 40-character previous commit ID for --rollback.")
        kind = subprocess.run(["git", "cat-file", "-t", rollback], capture_output=True, timeout=30)
        if kind.returncode or kind.stdout.strip() != b"commit":
            raise ValueError("Use a checkout containing the previous commit to verify the saved release.")
        files = release.manifest(rollback)
    if not files.get(Path("tools/rally"), (None, False))[1]:
        raise ValueError("The revision has no executable Rally CLI.")
    return rollback or head, files


def directory(path, *, optional_bin=False):
    """Validate one component. The optional alias can be skipped on a shared bin."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise ValueError(f"Use an owned directory without symlinks at {path}.")
    if optional_bin and info.st_mode & 0o022 == 0o020:
        return False
    if info.st_mode & 0o022:
        raise ValueError(f"Shared write access at {path}. Review its permissions and run chmod go-w {shlex.quote(str(path))}.")
    return True


def existing(link, releases, *, alias_for=None):
    if not os.path.lexists(link):
        return None
    if link.is_symlink() and link.lstat().st_uid == os.geteuid():
        path = Path(os.readlink(link))
        if path == alias_for:
            return path
        if path.is_relative_to(releases):
            parts = path.relative_to(releases).parts
            if len(parts) == 3 and re.fullmatch("[0-9a-f]{40}", parts[0]) and parts[1:] == ("tools", "rally"):
                return path
    raise ValueError(f"Refusing to replace an unrelated command at {link}. Inspect it first. "
                     "If it is your older Rally command, move it to a backup and rerun the installer. "
                     "You can also use tools/rally directly.")


def switch(link, previous, target):
    if previous is None:
        link.symlink_to(target)
    elif previous != target:
        staged = link.with_name(".rally-" + uuid.uuid4().hex)
        staged.symlink_to(target)
        os.replace(staged, link)


def install(*, dry_run=False, upgrade=False, rollback=None, sender_root=None):
    revision, files = source(rollback)
    home = Path.home() if sender_root is None else sender_root
    if sender_root is not None:
        from dispatcher import sender_root as managed
        if managed.MODULE not in files:
            raise ValueError("This revision does not support managed senders.")
        command = managed.check(home, directory)
    physical = home.resolve(strict=True)
    if home != physical:
        raise ValueError(f"Rally needs a physical home path. Check {physical} and set "
                         f"export HOME={shlex.quote(str(physical))} for the CLI and receiver.")
    base = home / ".local/share/rally-tools"
    releases = base / "releases"
    link = base / "bin/rally"
    alias = home / ".local/bin/rally"
    target = releases / revision / "tools/rally"
    for path in (home, home / ".local", base.parent, base, releases, link.parent):
        directory(path)
    use_alias = directory(alias.parent, optional_bin=sender_root is None)
    current = existing(link, releases)
    previous_alias = existing(alias, releases, alias_for=link) if use_alias else None
    # Earlier installers linked ~/.local/bin/rally straight to a release.
    old = current or (previous_alias if previous_alias != link else None)
    if rollback is not None and (not old or not (releases / revision).is_dir()):
        raise ValueError("Rollback requires an installed CLI and an existing saved release for that commit.")
    if old and old != target and not (upgrade or rollback):
        raise ValueError("A different Rally revision is installed. Use --upgrade to switch the CLI and managed Rally skill.")
    result = dict(ok=True, revision=revision, command=str(alias if use_alias else link),
                  launcher=str(target.parents[1] / release.generation(files)[0][0]),
                  dry_run=dry_run, previous=old.parents[1].name if old else None)
    if not use_alias:
        result["notice"] = f"Left group-writable {alias.parent} unchanged. Use the private command path."
    if not use_alias or shutil.which("rally") not in (str(alias), str(link)):
        result["path_hint"] = 'Run export PATH="$HOME/.local/share/rally-tools/bin:$PATH" in your shell.'
    if sender_root is not None:
        result.update(command=str(command), role="initiator-only", roster=str(home / managed.ROSTER),
                      notice="This private root has its own roster and outbox. No existing orders are migrated.",
                      path_hint=f'Run export PATH={shlex.quote(str(command.parent))}:"$PATH" in your shell.')
    record = base / release.INSTALL_RECORD
    if os.path.lexists(record):
        release.verify_record(record)
    if dry_run:
        if os.path.lexists(releases / revision):
            release.publish(base, revision, files, False, lock=ROOT / "tools/install.py")
        return result

    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if (existing(link, releases) != current or
                use_alias and existing(alias, releases, alias_for=link) != previous_alias):
            raise ValueError("The installed command changed. Run the installer again.")
        release.publish(base, revision, files, not rollback, lock=ROOT / "tools/install.py")
        if not os.path.lexists(record):
            # Publish a complete, single-link receipt with no overwrite window.
            from dispatcher import mailbox
            mailbox.publish(fd, record.name, release.RECORD, mailbox.MAX_REPLY)
        release.verify_record(record)
        link.parent.mkdir(mode=0o700, exist_ok=True)
        switch(link, current, target)
        if use_alias:
            alias.parent.mkdir(mode=0o700, exist_ok=True)
            switch(alias, previous_alias, link)
        if sender_root is not None:
            managed.publish(home)
        elif old and old != target and platform.system() == "Linux":
            from dispatcher import bundled_skill
            node = dict(role="worker", os="Linux", launcher=result["launcher"])
            result["updated_skills"] = bundled_skill.reconcile(home, node, previous=old.parents[1])
    finally:
        os.close(fd)
    result["next"] = "rally doctor" if (home / ".local/state/rally/config.json").is_file() else "rally init --help"
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="verify the checkout and show planned paths without writing")
    parser.add_argument("--sender-root", type=Path, metavar="DIR",
                        help="use a dedicated private 0700 directory for a sender CLI, roster and outbox")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--upgrade", action="store_true", help="switch the CLI and managed Linux skill, keeping previous releases")
    action.add_argument("--rollback", metavar="COMMIT", help="restore the CLI and managed Linux skill by full commit ID")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(install(**vars(args)), indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc))), file=sys.stderr)
        sys.exit(1)
