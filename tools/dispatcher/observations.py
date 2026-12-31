"""Read-only worker probes and hygiene accounting, including advisory desktop capacity."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import time

from . import desktop, inventory, resources

if __package__.startswith("tools."):
    from ..rally_session_identity import identity_key
else:
    from rally_session_identity import identity_key


def output(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} if args[0] == "git" else None
    return subprocess.run(args, env=env, capture_output=True, text=True, check=True, timeout=12).stdout


def physical_mib():
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // (1024 * 1024)


def memory_mib(system):
    if system == "Linux":
        fields = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        return int(fields["MemAvailable"].split()[0]) // 1024
    if system == "Darwin":
        report = output("vm_stat")
        size = re.search(r"page size of (\d+) bytes", report)
        pages = {label: int(count) for label, count in re.findall(
            r"^(Pages free|Pages speculative|Pages inactive|File-backed pages):[ \t]*(\d+)\.?[ \t]*$",
            report, flags=re.MULTILINE)}
        if not size or int(size[1]) <= 0 or "Pages free" not in pages:
            raise ValueError("invalid vm_stat memory report")
        available = pages["Pages free"] + reclaimable_pages(pages)
        return available * int(size[1]) // (1024 * 1024)
    raise ValueError("unsupported system")


def reclaimable_pages(pages):
    """Estimate file-cache headroom only while the kernel reports normal pressure."""
    try:
        cache = max(0, pages["File-backed pages"] - pages["Pages speculative"])
        inactive = pages["Pages inactive"]
        pressure = output("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level")
    except (KeyError, OSError, subprocess.SubprocessError):
        return 0
    # The page classes overlap. Inactive is only a ceiling on our estimate.
    # Retain half for active or dirty mappings, in addition to the node reserve.
    return min(inactive, cache) // 2 if pressure.strip() == "1" else 0


def sessions(fmt="#{session_name}", confirm=True):
    result = subprocess.run(["tmux", "list-sessions", "-F", fmt],
                            capture_output=True, text=True, timeout=8)
    if result.returncode:
        if "no server running" in result.stderr or "No such file or directory" in result.stderr:
            return sessions(fmt, False) if confirm else []
        raise ValueError("tmux census failed")
    return result.stdout.splitlines()


def capabilities(declared, search_path=None):
    """Check live executable discovery in the worker environment without running user commands."""
    if not isinstance(declared, dict):
        raise ValueError("expected a capability map")
    observed = {}
    for slug, executable in declared.items():
        if not isinstance(executable, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+.-]*", executable):
            raise ValueError("expected an executable basename")
        path = shutil.which(executable, path=search_path)
        observed[slug] = bool(path and os.path.isabs(path) and os.path.isfile(path))
    return observed


def harness_versions(declared, search_path=None):
    """Observed `--version` first lines for declared harness executables.

    Read-only and bounded; a harness that cannot report a version is
    omitted, which placement treats as unknown, never as current.
    """
    versions = {}
    if not isinstance(declared, dict):
        return versions
    for slug, executable in declared.items():
        if not isinstance(executable, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+.-]*", executable):
            continue
        path = shutil.which(executable, path=search_path)
        if not path:
            continue
        try:
            result = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        line = (result.stdout or result.stderr).strip().splitlines()
        if line and re.search(r"\d+(?:\.\d+)+", line[0]):
            versions[slug] = line[0][:120]
    return versions


def probe(declared=None, *, private_sessions=None, private_slots=0, search_path=None):
    system = platform.system()
    before = resources.cpu_ticks() if system == "Linux" else None
    report = dict(os=system, worker=platform.node(), at=time.time(), load=os.getloadavg()[0], cpus=os.cpu_count(),
                  available_mib=memory_mib(system),
                  sessions=sessions() if private_sessions is None else private_sessions)
    report["capabilities"] = capabilities({} if declared is None else declared, search_path)
    report["harness_versions"] = harness_versions({} if declared is None else declared, search_path)
    if system == "Linux":
        active = output("systemctl", "--user", "list-units", "rally-lane-*.scope", "fh-lane-*.scope",
                        "--state=active", "--no-legend", "--no-pager")
        used = len(active.splitlines())
        capacity = report["cpus"]
        report.update(resources.linux(before))
    else:
        report.update(resources.darwin())
        report["session_policy"] = desktop.SESSION_POLICY
        report["registration_policy"] = desktop.REGISTRATION_POLICY
        capacity, used = private_slots, len(report["sessions"])
    # This is the local execution pool only. Agent quota is measured separately on the desk.
    report["local_free"] = max(0, capacity - used)
    return report


def expiry(entry, registration, now):
    """Only a positive creator and an exact incarnation can produce a review candidate."""
    fields = ("machine", "session", "created", "identity")
    if (registration.get("creator") != "coordinator"
            or not all(entry.get(k) and entry[k] == registration.get(k) for k in fields)
            or type(entry["created"]) not in (int, float) or not 0 < entry["created"] <= now):
        return "protected"
    days = registration.get("review_days", 14)
    if type(days) is not int or days < 1:
        return "protected"
    return "review" if now - entry["created"] >= days * 86400 else "protected"


def incarnations():
    if platform.system() != "Linux":
        return [{"session": name, "identity": None} for name in sessions()]
    fmt = "\t".join(("#{session_name}", "#{session_id}", "#{session_created}", "#{pid}", "#{socket_path}"))
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    rows = []
    for line in sessions(fmt):
        name, sid, created, pid, socket = line.split("\t")
        ticks = Path(f"/proc/{int(pid)}/stat").read_text().rsplit(")", 1)[1].split()[19]
        identity = dict(machine=platform.node(), uid=os.getuid(), socket_path=socket, boot_id=boot,
                        server_pid=int(pid), server_start_ticks=int(ticks), session_id=sid,
                        session_created=int(created))
        rows.append(dict(machine=platform.node(), session=name, created=int(created), identity=identity_key(identity)))
    return rows


def hygiene(root, policy=None, *, plan=False, private_sessions=None):
    """Read local cache usage and Git's worktree metadata. No changes, even for stale entries."""
    policy = {} if policy is None else policy
    result = dict(worker=platform.node(), os=platform.system(), cache_kib=None, errors=[], at=time.time(),
                  home=inventory.home(root.parent, policy))
    try:
        result["sessions"] = (incarnations() if private_sessions is None else
                              [dict(session=name, identity=None) for name in private_sessions])
    except (IndexError, ValueError, OSError, subprocess.SubprocessError):
        result["errors"].append("session identity unknown")
    if platform.system() == "Darwin":
        result["session_policy"] = desktop.SESSION_POLICY
    else:
        try:
            result["cache_kib"] = int(output("du", "-sk", root.parent / ".cache").split()[0])
        except (ValueError, OSError, subprocess.SubprocessError):
            result["errors"].append("cache accounting incomplete")
    projects = inventory.projects(root, policy, output, plan=plan and result["os"] == "Linux")
    result["errors"].extend(result["home"]["errors"] + projects.pop("errors"))
    projects.pop("at")
    result.update(projects)
    return result
