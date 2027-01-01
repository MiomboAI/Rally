"""Create one private peer configuration from explicit, local enrollment choices."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import re

from . import desktop, mailbox, mesh, observations, scope
from .setup_cli import ADAPTERS, version


def roster(state, peers, workers):
    """Match only exact DNS labels. Never enroll unrelated devices from the netmap."""
    names = peers + workers
    if not names or len(set(names)) != len(names) or not all(mailbox.SLUG.fullmatch(s) for s in names):
        raise ValueError("Give each device one role using distinct lowercase Tailscale names.")
    if not workers:
        raise ValueError("Name at least one machine that can receive work with --worker NAME.")
    local = state["Self"]
    others = state.get("Peer") or {}
    if not isinstance(others, dict) or any(not isinstance(peer, dict) for peer in others.values()):
        raise ValueError("Unexpected device map. Check tailscale status.")
    candidates = [local, *others.values()]
    members = {}
    for name in names:
        matches = [entry for entry in candidates if (
            str(entry.get("DNSName") or entry.get("HostName") or "")).partition(".")[0].lower() == name]
        if len(matches) != 1:
            raise ValueError(f"Expected one device named {name}. Check tailscale status and use its exact DNS label.")
        device = matches[0]
        if device.get("Expired") or device.get("MachineAuthorized") is False or not isinstance(device.get("ID"), str) or not device["ID"]:
            raise ValueError(f"Check that {name} is signed in and has a stable device ID.")
        members[name] = device["ID"]
    if local.get("ID") not in members.values():
        raise ValueError("Include this device using --peer NAME or --worker NAME.")
    return dict(sorted(members.items())), next(
        name for name, device in members.items() if device == local["ID"])


def linux_worker(harness, pool, meter, slots, max_mib):
    if platform.system() != "Linux":
        raise ValueError("For a macOS receiver follow docs/native-macos.md. Use --peer for a sending-only device.")
    if harness not in ADAPTERS or not pool or not meter:
        raise ValueError("This worker needs --harness, --pool and --meter, --dedicated or --active-login. See docs/peers.md.")
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", pool):
        raise ValueError("Expected a local pool name.")
    if slots is None:
        slots = os.cpu_count() or 1
    if slots < 1:
        raise ValueError("--slots must be positive")
    pin = Path.home() / ".local/share/rally-tools/releases" / version() / "rally-run"
    if (not desktop.pinned(str(pin)) or not os.access(pin, os.X_OK)
            or pin.resolve() != pin.parent / "tools/rally_run.py"):
        raise ValueError("Install this revision with python3 -I tools/install.py and run the installed rally command.")
    # Leave headroom on smaller machines. Admission also measures available memory at launch.
    total = observations.physical_mib()
    reserve = min(1024, total // 4)
    if meter.expanduser().exists() and not meter.expanduser().is_file():
        raise ValueError("--meter needs a JSON file path.")
    if max_mib is None:
        max_mib = min(total - reserve - min(1024, total // 8), 1024 * 1024)
    scope.validate_mib(max_mib)
    if max_mib >= total - reserve:
        raise ValueError(f"--max-mib exceeds the memory available after reserving {reserve} MiB.")
    node = dict(role="worker", os="Linux", launcher=str(pin), slots=slots, reserve_mib=reserve,
                max_mib=max_mib, max_load=os.cpu_count() or 1, light_only=False, ttl=90,
                pools={harness: pool}, capabilities={harness: ADAPTERS[harness], "git": "git"},
                filesystem=dict(native=[], mounts={}), sync={})
    default = min(max_mib, 8192, max(64, (total - reserve) // 2))
    return dict(node=node, pool_cache=str(meter.expanduser().resolve()), default_mib=default)


def publish(path, config, *, dry_run):
    folder = path.parent
    if folder.resolve() != folder:
        raise ValueError(f"The roster directory {folder} must not be redirected. Use the physical path "
                         f"{folder.resolve()} and set HOME to the physical directory for both CLI and service.")
    if dry_run and not folder.exists():
        ancestor = next(p for p in folder.parents if p.exists())
        if not ancestor.is_dir() or not os.access(ancestor, os.W_OK | os.X_OK):
            raise ValueError(f"Cannot create a roster directory under {ancestor}.")
        return
    if not dry_run:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o777 != 0o700:
            raise ValueError(f"Choose a private directory you own. For a dedicated roster directory "
                             f"use chmod 700 on {folder}.")
        if not dry_run:
            mailbox.publish(fd, path.name, config, mailbox.MAX_REQUEST, indent=2)
    finally:
        os.close(fd)


def initialize(config_path, *, peer, worker, dry_run=False, sender_only=False, harness=None, pool=None,
               meter=None, slots=None, max_mib=None, dedicated=False, active_login=False, recover_login=False):
    path = config_path.absolute()
    if os.path.lexists(path):
        raise ValueError(f"Roster already exists at {path}. Use rally doctor to check it or --config for a new path.")
    if not worker:
        raise ValueError("Name the devices to enroll. See rally init --help.")
    if recover_login and not active_login:
        raise ValueError("Use --recover-login only with --active-login.")
    try:
        state = mesh.tailscale("status", "--json")
    except FileNotFoundError:
        raise ValueError(mesh.MISSING_CLI) from None
    except mesh.ERRORS:
        raise ValueError("Cannot read Tailscale status. Check the CLI and sign in on this device.") from None
    if not isinstance(state, dict) or not isinstance(state.get("Self"), dict) or state.get("BackendState", "Running") != "Running":
        raise ValueError("Tailscale is not running. Check tailscale status on this device.")
    members, local = roster(state, peer, worker)
    config = dict(members=members, workers=sorted(worker))
    if local in worker:
        if sender_only:
            raise ValueError("Enroll this private sender with --peer. Worker installs use the standard installer.")
        if dedicated or active_login:
            from . import collector
            if meter or harness != collector.HARNESS or (dedicated and active_login):
                raise ValueError(f"Use --dedicated or --active-login with --harness {collector.HARNESS} without --meter.")
            meter = collector.location(path, active=active_login)
            if os.path.lexists(meter):
                raise ValueError(f"Collector path already exists at {meter}. Choose a new roster path.")
            if active_login:
                config.update(login_pool=pool, login_cache=str(meter))
                if recover_login:
                    config["recover_login"] = True
            else:
                config["dedicated_pool"] = pool
        config.update(linux_worker(harness, pool, meter, slots, max_mib))
    elif dedicated or active_login or any(v is not None for v in (harness, pool, meter, slots, max_mib)):
        raise ValueError("This machine is an initiator. Set worker options on the receiving machine.")
    if config.get("pool_cache") == str(path):
        raise ValueError("Use separate files for the roster and meter.")
    mesh.validate_registry(config)
    publish(path, config, dry_run=dry_run)
    return dict(ok=True, dry_run=dry_run, config=str(path), local=local, workers=sorted(worker),
                initiators=sorted(peer), role="worker" if local in worker else "initiator-only",
                next="Repeat without --dry-run to create the roster." if dry_run else
                     "rally collect" if recover_login else "rally collect --watch" if dedicated or active_login else "rally doctor")
