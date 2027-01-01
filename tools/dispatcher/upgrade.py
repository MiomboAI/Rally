"""Local upgrade of an existing standalone installation from a reviewed Git checkout."""
from __future__ import annotations

from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import uuid

from . import bundled_skill, layout, mailbox, mesh, orders, repair, sync_local


def arguments(sub):
    cmd = sub.add_parser("upgrade", allow_abbrev=False,
                         help="preview or apply a verified local release with rollback on failed checks")
    cmd.add_argument("--checkout", type=Path, default=Path.cwd(), help="trusted clean Rally checkout (default cwd)")
    cmd.add_argument("--rollback", metavar="COMMIT", help="select a previously installed release")
    cmd.add_argument("--human", action="store_true", help="show pins and any required owner actions")
    action = cmd.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="read-only compatibility check (default)")
    action.add_argument("--apply", metavar="PLAN", help="revalidate and apply the exact local preview")


def _read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or info.st_size > 1048576):
            raise ValueError("Expected a private local roster.")
        raw = stream.read(1048577)
        if len(raw) != info.st_size or not raw:
            raise ValueError("Roster changed during the check.")
        return raw


def _replace(path, expected, value):
    tmp = path.with_name(".upgrade-" + uuid.uuid4().hex)
    with tmp.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())
    if _read(path) != expected:
        raise ValueError("Roster changed during the upgrade.")
    os.replace(tmp, path)


def _health(command, revision, roster):
    """Import the selected receiver and validate its local configuration, offline."""
    result = subprocess.run([sys.executable, "-I", "-B", str(command), "--version"],
                            capture_output=True, timeout=15)
    if result.returncode or result.stdout.strip() != revision.encode():
        raise ValueError("Installed CLI failed its version check.")
    probe = """
import json,sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parent))
from dispatcher import mesh, orders, peer
config = mesh.validate_registry(json.load(sys.stdin))
if config.get('node'):
    peer.LocalRoutes(config, mesh.ROOT, 'local')
    orders.validate_memory_rules(config, 'memory_mib')
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(command)],
                            input=roster, capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError("Candidate could not load the local roster and worker launcher.")


def _receiver(stack, state, apply):
    """Take the receiver's own lock. A preview never creates a lock file."""
    lock = state / "dispatcher.lock"
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(lock, flags | (os.O_CREAT if apply else 0), 0o600)
    except FileNotFoundError:
        if apply:
            raise
        return None
    stack.callback(os.close, fd)
    identity = repair.private_file(lock)
    info = os.fstat(fd)
    if (info.st_dev, info.st_ino) != identity or info.st_size:
        raise ValueError("Unexpected receiver lock.")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    return False


def _pins(home, base, install):
    link = base / "bin/rally"
    releases = base / "releases"
    current = install.existing(link, releases)
    if not current:
        raise ValueError("This command upgrades existing Rally installations only.")
    alias = home / ".local/bin/rally"
    if (install.directory(alias.parent, optional_bin=True)
            and install.existing(alias, releases, alias_for=link) not in (None, link)):
        raise ValueError("Migrate the legacy CLI alias with the installer first.")
    return link, current


def execute(path, checkout, *, apply=None, rollback=None, check=False, sender_only=False):
    """Preview without network, service changes or staging. Apply only while the owner is idle."""
    if __package__.startswith("tools."):
        from .. import install, release
    else:
        import install, release

    home = Path.home()
    state, base = home / ".local/state/rally", home / ".local/share/rally-tools"
    checkout = checkout.resolve(strict=True)
    if (os.getuid() != os.geteuid() or path != state / "config.json" or mailbox.local_project(home)
            or home.resolve() != home or not bundled_skill._private_state(home)):
        raise ValueError("Run upgrade as the local installation owner with the default private roster.")
    if apply is not None and (check or not re.fullmatch("[0-9a-f]{64}", apply)):
        raise ValueError("Supply the exact plan from a local preview.")
    for directory in (home, home / ".local", state.parent, base.parent, base, base / "releases", base / "bin"):
        install.directory(directory)
    with ExitStack() as stack:
        owner = stack.enter_context(sync_local.directory(home, base.relative_to(home), trusted=True))
        fcntl.flock(owner, (fcntl.LOCK_EX if apply else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        release.verify_record(base / release.INSTALL_RECORD)
        link, current = _pins(home, base, install)
        previous = current.parents[1].name
        revision, files = install.source(rollback, checkout=checkout)
        if sender_only:
            from . import sender_root
            if sender_root.MODULE not in files:
                raise ValueError("This revision does not support managed senders.")
        old_files = release.manifest(previous)
        lock = base / release.INSTALL_RECORD
        before_launcher = release.publish(base, previous, old_files, False, lock=lock)
        if not rollback:
            if subprocess.run(["git", "merge-base", "--is-ancestor", previous, revision],
                              capture_output=True, timeout=30).returncode:
                raise ValueError("Upgrade must fast-forward the installed release.")
        target = base / "releases" / revision
        command = target / "tools/rally"
        launcher = target / release.generation(files)[0][0]
        if rollback or os.path.lexists(target):
            release.publish(base, revision, files, False, lock=lock)
        before = _read(path)
        config = mesh.validate_registry(json.loads(before))
        node = config.get("node")
        role = "worker" if node else "initiator-only"
        after = before
        if "node" in config:
            if not isinstance(node, dict):
                raise ValueError("Unexpected worker declaration.")
            if (node.get("role") != "worker" or node.get("os") != platform.system()
                    or node.get("launcher") != before_launcher or "self" in config):
                raise ValueError("Review the current worker pin and role before upgrading.")
            layout.validate(node.get("filesystem", {}))
            orders.validate_memory_rules(config, "memory_mib")
            old_path = json.dumps(before_launcher).encode()
            if before.count(old_path) != 1:
                raise ValueError("The launcher pin must be unambiguous.")
            after = before.replace(old_path, json.dumps(str(launcher)).encode(), 1)
            node["launcher"] = str(launcher)
            if json.loads(after) != config:
                raise ValueError("The roster contains an unsupported launcher pin.")
        busy = _receiver(stack, state, False)
        blockers = []
        if busy:
            blockers.append("Receiver is active. Use the safe receiver restart procedure.")
        if platform.system() != "Linux" and node:
            blockers.append("Use the native enrollment upgrade procedure for this worker.")
        if (home / ".config/systemd/user/rally.service.d").exists():
            blockers.append("Managed service overrides require a coordinated release switch.")
        result = dict(previous=previous, revision=revision, role=role, preview=apply is None,
                      change=revision != previous, blockers=blockers, plan=None, ready=not blockers)
        if result["change"] and not blockers:
            result["plan"] = sync_local.fingerprint(["standalone-v1", str(home), os.getuid(), str(checkout),
                                                    previous, revision, rollback, hashlib.sha256(before).hexdigest()])
        if apply is None:
            return result
        if result["plan"] != apply:
            raise ValueError("Upgrade is blocked or the plan changed. Preview again.")
        if busy is None and _receiver(stack, state, True):
            raise ValueError("The receiver became active.")
        release.publish(base, revision, files, not rollback, lock=lock)
        _health(command, revision, after)
        if _pins(home, base, install)[1] != current or _read(path) != before:
            raise ValueError("Local pins changed during staging. Preview again.")
        state_fd = stack.enter_context(sync_local.directory(home, state.relative_to(home), trusted=True))
        bin_fd = stack.enter_context(sync_local.directory(home, link.parent.relative_to(home), trusted=True))
        try:
            if node:
                _replace(path, before, after)
                os.fsync(state_fd)
            install.switch(link, current, command)
            os.fsync(bin_fd)
            if _read(path) != after or _pins(home, base, install)[1] != command:
                raise ValueError("The selected pins could not be confirmed.")
            _health(link, revision, after)
        except (Exception, KeyboardInterrupt):
            # Restore only our own exact values, never a concurrent owner's edit.
            try:
                release.publish(base, previous, old_files, False, lock=lock)
                original = _read(path)
                selected = _pins(home, base, install)[1]
                if selected not in (current, command) or original not in (before, after):
                    raise ValueError("Concurrent change")
                if selected == command:
                    install.switch(link, selected, current)
                    os.fsync(bin_fd)
                if original != before:
                    _replace(path, after, before)
                    os.fsync(state_fd)
                _health(link, previous, before)
            except Exception:
                raise ValueError("Rollback unconfirmed. Inspect both local pins before starting the receiver.") from None
            return dict(result, ready=False, rolled_back=True, error="Activation failed. Previous release verified.")
        updated = [] if sender_only else bundled_skill.reconcile(
            home, node or dict(os="Linux", role="worker", launcher=str(launcher)), previous=current.parents[1])
        return dict(result, activated=True, updated_skills=updated,
                    next="Start the receiver and run rally verify --fleet." if node else "Run rally doctor.")


def run(path, *, human, **options):
    result = execute(path, **options)
    if human:
        print(f"{result['role']}  {result['previous']} -> {result['revision']}")
        for issue in result["blockers"]:
            print(issue)
        if not result["change"]:
            print("Already installed.")
        elif result["preview"] and result["plan"]:
            print("Apply with the same options and --apply " + result["plan"])
        else:
            print(result.get("error") or result.get("next", ""))
    else:
        print(json.dumps(result, indent=2))
    return int(not result["ready"])
