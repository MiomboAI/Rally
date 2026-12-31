"""Read-only checks. Never launch work or print private evidence."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import uuid

from . import collector, currency, desktop, glm, mesh, meter, observations, orders, placement, scope, sync
from .resources import public_quota
from .setup_cli import ADAPTERS, version
from .workspace import LINK_ONLY


class Report:
    def __init__(self):
        self.data = dict(ok=True, revision=version(), checks=[])

    def add(self, name, ok, detail, *, warning=False):
        if not ok and not warning:
            self.data["ok"] = False
        self.data["checks"].append(dict(check=name, status="ok" if ok else "warning" if warning else "error",
                                        detail=detail))


def command(argv, required):
    try:
        response = subprocess.run(argv, timeout=5, capture_output=True, text=True)
        return response.returncode == 0 and required in response.stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return False


def linux(report):
    if __package__.startswith("tools."):
        from .. import rally_sandbox
    else:
        import rally_sandbox
    abi = rally_sandbox.landlock_abi()
    report.add("landlock", abi >= rally_sandbox.MIN_ABI,
               f"Kernel ABI {abi}, need at least {rally_sandbox.MIN_ABI} (upstream Linux 6.2+).")
    report.add("launcher Python", command(["/usr/bin/python3", "-I", "-B", "-c",
               "import sys; print('ready' if sys.version_info >= (3, 11) else 'old')"], "ready"),
               "The Linux launcher needs /usr/bin/python3 at version 3.11 or later.")
    try:
        group = subprocess.check_output(["systemctl", "--user", "show", "--property=ControlGroup", "--value"],
                                        timeout=5, stderr=subprocess.DEVNULL, text=True).strip()
        if not group.startswith("/") or ".." in group.split("/"):
            raise ValueError("unknown user cgroup")
        controllers = (scope.CGROUPS / group.lstrip("/") / "cgroup.controllers").read_text().split()
    except (ValueError, OSError, subprocess.SubprocessError):
        controllers = []
    report.add("cgroups", {"cpu", "memory", "pids"}.issubset(controllers),
               "Worker scopes need cgroup v2 with cpu, memory and pids delegated to the user manager.")
    report.add("systemd-run", command(["systemd-run", "--help"], "--expand-environment"),
               "Worker scopes need systemd-run with --expand-environment support (systemd 254+).")
    report.add("user manager", command(["systemctl", "--user", "show", "--property=Version"], "Version="),
               "The receiver needs a working systemd user manager.")


def quota_detail(pool):
    quota = public_quota(pool)
    if "quota_pct" not in quota:
        return ""
    detail = f" Lowest remaining {quota['quota_pct']:g}%."
    if "five_hour_pct" in quota:
        detail += f" Five-hour remaining {quota['five_hour_pct']:g}%."
    if "weekly_pct" in quota:
        detail += f" Weekly remaining {quota['weekly_pct']:g}%."
    return detail


def provider_advice(reason):
    """Only fixed local guidance may be derived from remote diagnostics."""
    if not isinstance(reason, str):
        return ""
    harness, _, detail = reason.partition(" ")
    if harness in ADAPTERS:
        reason = detail
    if reason.startswith(meter.SIGNED_OUT):
        return "Provider signed out. Check the worker's current login before collecting again."
    if reason.startswith("active login changed during collection"):
        return "Login changed during collection. Wait for a complete reading of the new login."
    if reason.startswith("active login observation stale"):
        return "Login reading stale or future-dated. Check rally collect on the worker and verify its clock."
    if reason.startswith("active login or quota not verified"):
        return "Login or quota unverified. Check the receiver login and run rally collect on the worker."
    if reason.startswith(("provider observation stale", "pool window expired")):
        return "Provider reading expired. Refresh the worker's provider meter and check its clock."
    if reason.startswith(("pool capped", "pool exhausted")):
        return "Provider limit reached. Wait for fresh evidence after the reset."
    return ""


def providers(report, config, node, harnesses):
    pools = placement.declared_pools(node)
    if not pools:
        report.add("provider", False, "Set node.pools to the local pool for each harness.")
    for i, pool in enumerate(pools, 1):
        label = f"provider {i}"
        try:
            row = meter.configured(config, pool, node["ttl"], include_quota=True)
            harness = row["harness"]
            if harness not in harnesses or node.get("pools", {}).get(harness, pool) != pool:
                report.add(label, False, "Match the meter harness to node.pools and node.capabilities.")
                continue
            shares = config.get("shares", {}).get(pool)
            if shares is not None and (not isinstance(shares, dict)
                                       or not all(type(v) is int and v >= 0 for v in shares.values())
                                       or sum(shares.values()) > row["free"] or not shares.get(report.data["local"])):
                report.add(label, False, "Check shares against measured pool slots and allocate this worker a share.")
                continue
            if row.get("local_limit"):
                detail = f"Fresh {harness} login, model and quota. Local limit {row['local_limit']}, provider slots unknown."
            else:
                detail = f"Fresh login, model and capacity evidence for {harness}."
            report.add(label, True, detail + quota_detail(row))
        except meter.PoolUnavailable as exc:
            if pool == config.get("glm_pool") and exc.reason.startswith("active login "):
                detail = f"Pi {exc.reason}. Check the receiver login, model list and quota endpoint."
            else:
                detail = provider_advice(exc.reason) or exc.reason
            report.add(label, False, detail + quota_detail(exc.quota), warning=exc.reason in ("pool capped", "pool exhausted"))
        except FileNotFoundError:
            hint = "Run rally collect --watch." if pool in (config.get("dedicated_pool"), config.get("login_pool")) else (
                "Configure a local collector and verify pool_cache.")
            report.add(label, False, "Meter file missing. " + hint)
        except mesh.ERRORS as exc:
            reason = str(exc) if type(exc) in (ValueError, meter.SuspectMeter) and str(exc).startswith(
                ("provider ", "invalid meter", "quota ", "missing measured ", "unknown or expired ",
                 "credential expired", "suspect meter", "invalid observation")) else "Invalid provider evidence"
            report.add(label, False, reason + ". Check the collector, pool_cache and provider_cache.")


def memory_rules(report, config):
    """Validate every entry, including labels a generic probe cannot match."""
    for key in ("memory_mib", "memory_floor_mib"):
        if key not in config:
            continue
        try:
            orders.validate_memory_rules(config, key)
        except ValueError:
            report.add(key, False, "Check rule names and limits in docs/resources.md. Use 64 to 1048576 MiB.")
        else:
            report.add(key, True, "Rule names and memory limits are valid.")


def resources(report, config, node):
    try:
        scope.validate_mib(node["max_mib"])
        budget = orders.memory_mib(config, {}, None)
        reserve = node["reserve_mib"]
        if budget > node["max_mib"] or any(type(node[k]) is not int or node[k] < 1 for k in ("slots", "ttl")):
            raise ValueError()
        if not placement.number(node["max_load"]) or not node["max_load"] or not placement.number(reserve):
            raise ValueError()
    except mesh.ERRORS:
        report.add("resources", False, "Check slots, ttl, load and memory settings against docs/resources.md.")
        return
    detail = f'{node["slots"]} slots, default {budget} MiB, reserve {reserve} MiB, maximum {node["max_mib"]} MiB.'
    if node["os"] == "Linux" and budget + reserve >= (total := observations.physical_mib()):
        report.add("resources", False, f"{detail} No headroom on {total} MiB. Lower the default or reserve.")
        return
    try:
        available = observations.memory_mib(node["os"])
    except mesh.ERRORS:
        report.add("resources", False, detail + " Cannot measure available memory.", warning=True)
        return
    if budget + reserve > available:
        report.add("resources", False, f"{detail} Only {available} MiB currently available.", warning=True)
    else:
        report.add("resources", True, detail)


def worker(report, config, node, *, live=False):
    from .peer import LocalRoutes
    if not isinstance(node, dict) or not desktop.supervised(node) or node.get("os") != platform.system():
        report.add("worker", False, "Check the worker role, local OS and native enrollment in node. See docs/peers.md.")
        return
    try:
        routes = LocalRoutes(config, mesh.ROOT, report.data["local"])
    except mesh.ERRORS:
        report.add("launcher", False, "Check node.launcher, installed release and filesystem declaration in docs/peers.md.")
    else:
        pin = routes.launcher.parent.name
        same = pin == report.data["revision"]
        report.add("launcher", same, pin if same else f"Worker pinned to {pin}. Review before switching.", warning=True)
    resources(report, config, node)
    declared = node.get("capabilities", {})
    search = None
    if node["os"] == "Darwin":
        from . import darwin, native_app, seatbelt
        try:
            darwin.authorize(desktop.policy(node))
            for tool in ("git", "tmux", "xcrun", "sandbox-exec"):
                darwin.executable(tool)
        except mesh.ERRORS:
            report.add("native", False, "Check native enrollment, UID, launcher, Git, tmux, Xcode and sandbox-exec. "
                       "See docs/native-macos.md.")
        else:
            report.add("native", True, "Enrollment and native tools found. The receiver verifies sandbox execution.")
        search = native_app.search_path(declared, seatbelt.PATH)
    else:
        for exe in ("git", "tmux"):
            report.add(exe, bool(shutil.which(exe)), f"The receiver needs {exe} on PATH.")
        linux(report)
    observed = observations.capabilities(declared, search)
    harnesses = ADAPTERS.keys() & declared.keys()
    if not harnesses:
        report.add("harness", False, "Declare a supported harness in node.capabilities. See rally init --help.")
    for harness in sorted(harnesses):
        report.add(harness, declared[harness] == ADAPTERS[harness] and observed[harness],
                   f"Expected {ADAPTERS[harness]} on the receiver PATH.")
        required = node.get("required_registrations", {}).get(harness)
        if (node.get("sync") or required) and harness not in node.get("sync", {}):
            report.add("registration", False, f"{harness} registration missing from node.sync.", warning=not required)
    providers(report, config, node, harnesses)
    if live or config.get("release_cache"):
        commands = {h: ADAPTERS[h] for h in harnesses if observed[h] and declared[h] == ADAPTERS[h]}
        sample = dict(harness_versions=observations.harness_versions(commands, search))
        currency.Releases(config).attach(sample, node)
        for harness in sorted(commands):
            reason = currency.rejection(harness, node, sample)
            report.add(harness + " release", not reason, reason or "Current stable version verified.")


def checkout(report, name, row):
    check = name + " checkout"
    problem = row.get("project_blocker")
    if row.get("project_available") is True and not problem:
        report.add(check, True, "Canonical checkout found.")
        return True
    if problem == "multiple canonical clones, specify --repo":
        detail = "Multiple canonical checkouts. Select one with --repo NAME or amend the queued order."
    elif problem == LINK_ONLY:
        detail = ("The checkout link has no write approval. Check the current project name. "
                  "The original sender can use rally amend TASK_ID --new-project NAME on an unstarted order.")
    elif problem == "canonical clone missing for project":
        detail = "Canonical checkout missing. Check the project name and mount or choose a worker with the checkout."
    else:
        detail = "Checkout unconfirmed. Check the worker's project directory, mounts and receiver version."
    report.add(check, False, detail, warning=True)
    return False


def recovery_checks(report, name, row):
    advice = {provider_advice(row.get("blocker"))}
    reasons = row.get("provider_blockers")
    if isinstance(reasons, dict):
        advice.update(provider_advice(reason) for reason in reasons.values())
    for pool in row.get("pools", []):
        advice.add(provider_advice(pool.get("blocker")))
        if row.get("state") in ("idle", "busy", "full") and not row.get("stale_at") and (detail := quota_detail(pool)):
            harness = pool.get("harness")
            label = harness if isinstance(harness, str) and harness in ADAPTERS else "provider"
            report.add(f"{name} {label} quota", True, detail.strip())
        if hint := sync.registration_advice(pool.get("registration_warning")):
            advice.add("Optional registration drift. " + hint)
        if hint := sync.registration_advice(pool.get("capability_blocker")):
            advice.add("Required registration unavailable. " + hint)
    for hint in sorted(advice - {""}):
        report.add(name + " recovery", False, hint, warning=True)


def live_workers(report, network, *, project=None, repo=None):
    body = dict(action="load")
    if project:
        body["project"] = project
    if repo:
        body["repo"] = repo
    responses = network.gather(dict(request=uuid.uuid4().hex, project="", body=body))
    confirmed = False
    for name in sorted(network.workers):
        row = responses.get(name) or {}
        if (not isinstance(row, dict) or row.get("unreachable") or row.get("machine") != name
                or not row.get("state") or not isinstance(row.get("pools", []), list)
                or not all(isinstance(p, dict) for p in row.get("pools", []))):
            report.add(name, False, "No confirmed worker response. Check rally serve, transport and peer rosters.")
            continue
        if (row["state"] not in ("idle", "busy") or not placement.number(row.get("occupied", 0))
                or not placement.number(row.get("slots")) or row.get("occupied", 0) >= row["slots"]):
            report.add(name, False, "No confirmed free worker slot. See rally load --human.", warning=True)
        elif (not placement.number(row.get("spare_mib")) or not placement.number(row.get("default_mib", 1024))
              or row["spare_mib"] < row.get("default_mib", 1024)):
            report.add(name, False, "Insufficient confirmed memory for a default task. See rally load --human.", warning=True)
        elif row.get("blocker") or not any(placement.number(p.get("free")) and p["free"] > 0 and not p.get("blocker")
                                           for p in row.get("pools", [])):
            report.add(name, False, "Receiver responding with limited availability. See rally load --human.", warning=True)
        else:
            report.add(name, True, "Receiver responding with available provider capacity.")
        if project and checkout(report, name, row):
            confirmed = True
        recovery_checks(report, name, row)
        pin, receiver = row.get("launcher_revision"), row.get("receiver_revision")
        if receiver and pin and receiver != pin:
            report.add(name + " release", False, "Receiver and launcher revisions differ. Check node.launcher "
                       "and the running service before upgrading.", warning=True)
        elif pin and pin != report.data["revision"]:
            report.add(name + " release", False, "Worker launcher differs from this CLI. Review rally load.", warning=True)
    if project and not confirmed:
        report.add("checkout", False, "No worker confirmed the requested checkout. Review the worker checks above.")


def inspect(config_path, *, live=False, project=None, repo=None):
    report = Report()
    if ((project is not None and (not live or not isinstance(project, str) or len(project) > 96
                                  or not orders.SLUG.fullmatch(project)))
            or (repo is not None and (not project or not isinstance(repo, str) or not orders.NAME.fullmatch(repo)))):
        report.add("checkout", False, "Use rally doctor --live --project SLUG with an optional --repo NAME.")
        return report.data
    try:
        if not config_path.is_file():
            report.add("roster", False, "No roster found. Use rally init --help or try rally dashboard --demo.")
            return report.data
        config = mesh.registry(config_path)
        private = all(p.stat().st_uid == os.geteuid() and not p.stat().st_mode & 0o077 and not p.is_symlink()
                      for p in (config_path, config_path.parent))
        report.add("roster", private, "Roster loaded." if private else
                   "Use an owned, private directory (0700) and a private roster (0600).")
    except mesh.ERRORS as exc:
        report.add("roster", False, str(exc) if type(exc) is ValueError else "Cannot read roster. See docs/peers.md.")
        return report.data
    memory_rules(report, config)
    network = mesh.Mesh(config, timeout=5)
    if not network.workers:
        report.add("workers", False, "There are no receivers in workers.")
    try:
        name = network.name
    except FileNotFoundError:
        report.add("identity", False, mesh.MISSING_CLI)
        return report.data
    except (AttributeError, *mesh.ERRORS):
        report.add("identity", False, "Check tailscale status, local device ID and members. See docs/peers.md.")
        return report.data
    receives = name in network.workers
    report.data.update(local=name, role="worker" if receives else "initiator-only")
    report.add("identity", True, f'{name} is configured as {report.data["role"]}.')
    if config.get("recover_login", False) is not False:
        try:
            enabled = (config["recover_login"] is True and receives and private and platform.system() == "Linux"
                       and meter.login_slots(config) > 0
                       and config["login_cache"] == str(collector.location(config_path, active=True))
                       and config_path.resolve() == config_path.absolute())
        except (AttributeError, *mesh.ERRORS):
            enabled = False
        report.add("login recovery", enabled, "Receiver fallback enabled. A running collector takes priority."
                   if enabled else "Use recover_login only with a private Linux active-login worker roster.")
    if any(k in config for k in ("glm_pool", "glm_cache", "glm_slots")):
        try:
            limit, _ = glm.policy(config, config["node"]["ttl"])
            enabled = (receives and private and platform.system() == "Linux"
                       and config["glm_cache"] == str(glm.location(config_path))
                       and config_path.resolve() == config_path.absolute())
        except (AttributeError, *mesh.ERRORS):
            enabled = False
        report.add("GLM quota", enabled, f"Receiver checks Pi quota. Local limit {limit}, provider slots unknown."
                   if enabled else "Check the private Linux roster, distinct Pi pool, .glm path and local limit.")
    if receives:
        try:
            worker(report, config, config.get("node"), live=live)
        except (AttributeError, *mesh.ERRORS):
            report.add("worker", False, "Invalid worker configuration. Check node and provider declarations in docs/peers.md.")
    elif config.get("node"):
        report.add("worker", False, "An initiator-only device cannot have a local receiver in node.")
    if live:
        try:
            live_workers(report, network, project=project, repo=repo)
        except (AttributeError, *mesh.ERRORS):
            report.add("workers", False, "Could not read worker status. Check rally load --human.")
    return report.data
