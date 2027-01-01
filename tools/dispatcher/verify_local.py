"""Read-only evidence for an inventory-authorized release check."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
import time

from .orders import ADAPTERS
from . import (bundled_skill, inventory_discovery as discovery, inventory_links, inventory_store,
               mesh, meter, placement, provider_wait, sync, sync_local)

REVISION = re.compile("[0-9a-f]{40}")
ERRORS = (*mesh.ERRORS, AttributeError, ImportError)


def _script_entry(home, path):
    """Recognize the pinned native launcher without executing or sourcing it."""
    inventory_links.source_info(home, dict(kind="capability", source=str(path.relative_to(home))))
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 512:
            return None
        content = stream.read(513)
    match = re.fullmatch(
        rb'#!/bin/sh\n(?:export PATH="\$PATH:/usr/local/bin:/opt/homebrew/bin"\n)?'
        rb'exec /(?:opt/homebrew|usr/local)/bin/python3(?:\.[0-9]{1,2})? -I -B '
        rb'"\$HOME/(\.local/share/rally-tools/releases/[0-9a-f]{40}/tools/rally)" "\$@"\n?',
        content)
    if match:
        return home / match[1].decode("ascii")


def cli_revision(home):
    """Inspect the installed entry point without starting another process."""
    try:
        public = home / ".local/bin/rally"
        path = public.resolve(strict=True)
        if path == public:
            path = _script_entry(home, public)
            if not path:
                return None
        release = path.parent.parent
        if (release.parent == home / ".local/share/rally-tools/releases"
                and REVISION.fullmatch(release.name) and path == release / "tools/rally"):
            inventory_links.source_info(home, dict(kind="capability", source=str(path.relative_to(home))))
            return release.name
    except ERRORS:
        pass
    return None


def sender_revision(home):
    """A checkout, redirected alias or shared command path cannot attest to a sender pin."""
    if __package__.startswith("tools."):
        from .. import install, release
    else:
        import install, release
    try:
        public = home / ".local/bin/rally"
        base = home / ".local/share/rally-tools"
        releases, private = base / "releases", base / "bin/rally"
        if home.resolve(strict=True) != home:
            return None
        for directory in (home, home / ".local", public.parent):
            install.directory(directory)
        if public.is_symlink():
            pin = install.existing(public, releases, alias_for=private)
            if pin == private:
                install.directory(private.parent)
                pin = install.existing(private, releases)
                release.verify_record(base / release.INSTALL_RECORD)
            if not pin or pin != public.resolve(strict=True):
                return None
        return cli_revision(home)
    except ERRORS:
        return None


def marker(home, directory):
    with sync_local.directory(home, directory) as fd:
        handle = os.open("SKILL.md", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(handle, "rb") as stream:
            info = os.fstat(handle)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or not 0 < info.st_size <= discovery.MAX_BYTES):
                raise ValueError("invalid skill file")
            data = stream.read(discovery.MAX_BYTES + 1)
            if len(data) != info.st_size or os.fstat(handle).st_mtime_ns != info.st_mtime_ns:
                raise ValueError("skill changed")
            return hashlib.sha256(data).hexdigest()


def release_skill(home, node):
    """Resolve the configured, published launcher and read its bundled marker."""
    launcher = Path(node["launcher"])
    if (launcher.name not in ("rally-run", "fh-run") or str(launcher) != node["launcher"]
            or not launcher.is_symlink()):
        raise ValueError("expected a pinned release launcher")
    source = bundled_skill._source(home, launcher.parent, selected=launcher)
    return launcher.parent.name, source, marker(home, Path(source))


def _roots(views):
    roots = {path: dict(harness=name, declared=False) for name, path in discovery.SKILL_ROOTS.items()}
    for harness, view in views.items():
        skills = view["skills"]
        for spec in skills if isinstance(skills, list) else [skills]:
            directory = str(sync_local.relative(spec["directory"]))
            root = roots.setdefault(directory, dict(harness=discovery.display_name(harness), declared=False))
            if "rally" in spec["entries"]:
                root["declared"] = True
            if len(roots) > discovery.MAX_ROOTS:
                raise ValueError("too many skill roots")
    return roots


def _links(home, views, expected, owners):
    for directory, meta in _roots(views).items():
        row = dict(meta, target="unknown", content="unknown", ownership="unknown")
        receipt = owners.get((directory, "rally"))
        try:
            root = discovery._skill_path(home, Path(directory))
            with sync_local.directory(home, root) as fd:
                digest, _ = inventory_links.inspect_link(fd, "rally")
            if digest is None:
                raise FileNotFoundError
            try:
                with sync_local.directory(home, root, trusted=True):
                    pass
            except sync_local.UntrustedDirectory:
                row["unsafe_directory"] = True
            if receipt:
                row["ownership"] = "owned" if digest == receipt and str(root) == directory else "changed"
            else:
                row["ownership"] = "external"
            path = discovery._skill_path(home, root / "rally")
            if bundled_skill.PUBLISHED.fullmatch(str(path)):
                row["target"] = "release"
                row["revision"] = path.parents[2].name
            else:
                row["target"] = "custom"
            if expected:
                row["content"] = "matches" if marker(home, path) == expected else "differs"
        except FileNotFoundError:
            if row["ownership"] == "unknown" and not meta["declared"] and not receipt:
                continue  # An unused harness is not an installation request.
            row["content"] = "missing"
        except ERRORS:
            pass
        yield row


def _meters(config, now):
    node = config["node"]
    for index, pool in enumerate(placement.declared_pools(node), 1):
        # A roster key or a provider's pool name can contain a login. Publish
        # only the supported harness, an ordinal or a fixed built-in collector tag.
        keys = [k for k, value in node.get("pools", {}).items() if value == pool]
        label = next((h for h in ADAPTERS if any(k == h or k.startswith(h + "-") for k in keys)), None)
        try:
            # With separate files the quota uses the worker's lifetime.
            # configured() enforces the shorter login lifetime independently.
            ttl = node["ttl"]
            if not config.get("provider_cache"):
                ttl = min(ttl, config.get("provider_ttl", ttl))
            reading = meter.configured(config, pool, ttl, now, include_quota=True)
            label = reading["harness"] if reading["harness"] in ADAPTERS else label
            state = "measured"
        except meter.PoolUnavailable as exc:
            label = exc.harness if exc.harness in ADAPTERS else label
            if exc.reason == "pool exhausted" and exc.quota.get("quota_pct") == 0:
                state = "exhausted"
            else:
                state = provider_wait.explain([exc.reason], now=now).get("cause", "unverified")
        except FileNotFoundError:
            state = "missing"
        except ERRORS as exc:
            state = "stale" if "observation stale" in str(exc) else "unverified"
        item = dict(harness=label or f"meter-{index}", state=state)
        if label == "pi" and pool == config.get("glm_pool") and "pi" in keys:
            item["collector"] = "glm"
        yield item


def inspect(home, config, receiver, sample):
    node = config["node"]
    views = node.get("sync", {})
    result = dict(cli=cli_revision(home), receiver=receiver, launcher=None, bundled=None,
                  probe="unknown", declarations=[], links=[], meters=[], complete=False)
    try:
        revision, _, digest = release_skill(home, node)
        result.update(launcher=revision, bundled=digest)
    except ERRORS:
        pass
    now = time.time()
    if sample.get("error"):
        result["probe"] = "failed"
    elif sync.fresh(sample.get("at"), now, node["ttl"]):
        result["probe"] = "fresh"
    elif sample.get("at"):
        result["probe"] = "stale"
    result["meters"] = list(_meters(config, now))
    try:
        owners = inventory_store.owners(home)
        result["links"] = list(_links(home, views, result["bundled"], owners))
        local = sync_local.inspect(home, views)
        for harness, view in views.items():
            report = sample.get("sync", {}).get(harness)
            result["declarations"].append(dict(
                harness=discovery.display_name(harness),
                current=sync.ready(report, view, now, node["ttl"]),
                matches=sync.ready(local[harness], view, now, node["ttl"])))
        result["complete"] = True
    except ERRORS:
        pass
    return result
