"""Follow the installed Rally skill across receiver and CLI release switches."""
from __future__ import annotations

from copy import deepcopy
import fcntl
import os
from pathlib import Path
import platform
import re
import sqlite3
import stat
import uuid

from . import inventory_links, inventory_store, sync_local


PUBLISHED = re.compile(r"\.local/share/rally-tools/releases/[0-9a-f]{40}/tools/skills/rally")
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, sqlite3.Error, OverflowError)


def _source(home, release, *, selected=None):
    """Recognize the exact installed layout, including a trusted, unredirected marker."""
    source = str((release / "tools/skills/rally").relative_to(home))
    if not PUBLISHED.fullmatch(source):
        raise ValueError("not a published skill")
    inventory_links.source_info(home, dict(kind="skill", source=source))
    # Accept pre-rename releases (fh-run -> tools/fh_run.py) during soak.
    launcher = script = None
    pairs = (("rally-run", "tools/rally_run.py"),
             ("fh-run", "tools/rally_run.py"),
             ("fh-run", "tools/fh_run.py"))
    if os.path.lexists(release / "rally-run"):
        pairs = pairs[:1]
    for name, target in pairs:
        candidate = release / name
        if candidate.is_symlink() and os.readlink(candidate) == target:
            launcher, script = candidate, release / target
            break
    if (launcher is None or launcher.resolve(strict=True) != script
            or (selected is not None and selected.resolve(strict=True) != script)):
        raise ValueError("unverified release")
    inventory_links.source_info(home, dict(kind="capability", source=str(script.relative_to(home))))
    return source


def _follow(views, source):
    """Bind release pins only in the runtime view. Respect private overrides."""
    from .inventory_discovery import SKILL_ROOTS

    targets = {directory: name for name, directory in SKILL_ROOTS.items()}
    custom = set()
    updated = deepcopy(views)
    for harness, view in updated.items():
        roots = view["skills"]
        for root in roots if isinstance(roots, list) else [roots]:
            entries = root["entries"]
            if "rally" not in entries:
                continue
            directory = sync_local.relative(root["directory"])
            if directory.name != "skills":
                raise ValueError("invalid skill directory")
            if PUBLISHED.fullmatch(entries["rally"]):
                entries["rally"] = source
                targets[str(directory)] = harness
            else:
                custom.add(str(directory))
    for directory in custom:
        targets.pop(directory, None)
    return updated, targets


def _private_state(home):
    state = home / ".local/state/rally"
    info = state.lstat()
    return (stat.S_ISDIR(info.st_mode) and state.resolve(strict=True) == state
            and info.st_uid == os.getuid() and not info.st_mode & 0o077)


def eligible_targets(home, targets):
    """Release links only. Both automatic upgrades and owner repairs respect overrides."""
    from . import inventory_catalog
    targets = dict(targets)
    for item in inventory_catalog.staged(home).values():
        if item["kind"] == "skill" and item["name"] == "rally":
            targets.pop(item["target"], None)
    return targets


def _record(home, harness, action, change):
    operation = dict(kind="skill", name="rally", harness=harness, action=action)
    result = inventory_store.record(home, "rally", uuid.uuid4().hex, operation, change)
    return result["ok"]


def add_missing(home, harness, target, source):
    """Handle a missing bundled link on Linux. None delegates ordinary additions."""
    if platform.system() != "Linux" or not PUBLISHED.fullmatch(str(source.relative_to(home))):
        return None

    def create():
        row = inventory_links.describe(home, item, None)
        digest = inventory_links.apply(home, item, None, "install", row["token"])
        return item["target"], "rally", digest, "Bundled skill added."

    try:
        item = dict(kind="skill", name="rally", target=str(target.parent),
                    source=_source(home, source.parents[2]))
        return _private_state(home) and _record(home, harness, "install", create)
    except ERRORS:
        return False


def _refresh(home, harness, directory, source, owned, previous):
    with sync_local.directory(home, Path(directory)) as fd:
        digest, current = inventory_links.inspect_link(fd, "rally")
        if not owned or digest != owned or not current or current == str(home / source):
            return False
        old = Path(current)
        if (not old.is_absolute() or len(old.parents) < 3
                or previous is not None and old.parents[2] != previous
                or current != str(home / _source(home, old.parents[2]))):
            return False
    item = dict(kind="skill", name="rally", target=directory, source=source)
    row = inventory_links.describe(home, item, owned)
    if "update" not in row["actions"]:
        return False

    def change():
        digest = inventory_links.apply(home, item, owned, "update", row["token"])
        return directory, "rally", digest, "Bundled skill updated."

    return _record(home, harness, "update", change)


def reconcile(home, node, *, previous=None):
    """Adjust the runtime view and advance only unchanged, receipt-owned Linux links."""
    count = 0
    try:
        launcher = Path(node["launcher"])
        if (launcher.name not in ("rally-run", "fh-run") or str(launcher) != node["launcher"]
                or node.get("role") != "worker" or node.get("os") != platform.system()):
            return 0
        source = _source(home, launcher.parent)
        views, targets = _follow(node.get("sync", {}), source)
        if views:
            node["sync"] = views
        if node["os"] != "Linux":
            return 0
        # No new state on an unmanaged installation. External links, including
        # ones that happen to reference a prior release, never prove ownership.
        if not _private_state(home):
            return 0
        owners = inventory_store.owners(home)
        if not owners:
            return 0
        for directory, harness in eligible_targets(home, targets).items():
            owned = owners.get((directory, "rally"))
            if owned:
                try:
                    count += _refresh(home, harness, directory, source, owned, previous)
                except ERRORS:
                    continue  # Keep unrelated harnesses usable. Inventory still shows drift.
    except ERRORS:
        pass  # Optional registrations must not break a receiver or CLI upgrade.
    return count


def maintain(home, path, config, revision):
    """Retry missed Linux link updates only while the installed pins agree."""
    from . import refresh
    node = config.get("node", {})
    if (platform.system() != "Linux" or node.get("os") != "Linux"
            or path != home / ".local/state/rally/config.json"):
        return {}
    base = home / ".local/share/rally-tools"
    try:
        if not _private_state(home):
            return {"state": "unverified"}
        with sync_local.directory(home, base.relative_to(home), trusted=True) as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            launcher = Path(node["launcher"])
            if (launcher.parent != base / "releases" / revision
                    or (base / "bin/rally").resolve(strict=True) != launcher.parent / "tools/rally"):
                return {"state": "release_mismatch"}
            source = _source(home, launcher.parent, selected=launcher)
            with sync_local.directory(home, path.parent.relative_to(home), trusted=True) as fd:
                current = refresh.saved(fd, path.name)
            if current.get("node", {}).get("sync"):
                current["node"]["sync"], _ = _follow(current["node"]["sync"], source)
            if current != config:
                return {"state": "roster_changed"}
            count = reconcile(home, dict(node))
            return dict(state="checked", updated=count)
    except BlockingIOError:
        return {"state": "upgrade_in_progress"}
    except ERRORS:
        return {"state": "unverified"}
