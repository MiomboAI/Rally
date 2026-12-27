"""Desk checks for complete, current worker inventories and open findings."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import PurePosixPath
import subprocess
import time

from . import desktop, layout, sync
from .observations import expiry
from .sync_local import fingerprint


def _current(report, node, now):
    return (isinstance(report, dict)
            and sync.fresh(report.get("at"), now, node.get("ttl"))
            and report.get("declaration") == fingerprint(node.get("filesystem", {}))
            and isinstance(report.get("errors"), list))


def home_status(report, node, now):
    if (not _current(report, node, now) or type(report.get("visible")) is not int
            or not isinstance(report.get("strays"), list) or not isinstance(report.get("skill_roots"), list)
            or report["visible"] < len(report["strays"])
            or not all(isinstance(e, dict) and isinstance(e.get("name"), str)
                       and isinstance(e.get("kind"), str) for e in report["strays"])
            or not all(isinstance(n, str) for n in report["skill_roots"])):
        return False, {"reason": "missing, stale or invalid home inventory"}
    counts = dict(strays=len(report["strays"]), skill_roots=len(report["skill_roots"]),
                  errors=len(report["errors"]))
    return not any(counts.values()), counts


def review_reasons(tree):
    return [key for key in ("missing", "prunable", "invalid_marker") if tree[key]]


def absent_targets(report, node, targets):
    """A worktree entry for a different project cannot satisfy a reservation."""
    observed = {(w["repository"].split("/")[0], w["path"]) for w in report["worktrees"]}
    mounts = node.get("filesystem", {}).get("mounts", {})
    return sorted(path for path in targets if not any(
        (PurePosixPath(path).parts[-3], candidate) in observed
        for candidate in layout.target_paths(path, mounts)))


def _repository(key):
    return (isinstance(key, str) and len(key.split("/")) <= 2
            and all(layout.component(part) for part in key.split("/")))


def _tree(row):
    if not isinstance(row, dict) or not isinstance(row.get("path"), str):
        return False
    path = PurePosixPath(row["path"])
    flags = ("missing", "prunable", "invalid_marker", "locked")
    return (path.is_absolute() and ".." not in path.parts and str(path) == row["path"]
            and _repository(row.get("repository")) and all(type(row.get(k)) is bool for k in flags))


def project_status(report, node, now, targets=()):
    if not _current(report, node, now) or not all(
            isinstance(report.get(key), list) for key in ("repositories", "worktrees", "misplaced")):
        return False, {"reason": "missing, stale or invalid project inventory"}
    repos, trees, misplaced = report["repositories"], report["worktrees"], report["misplaced"]
    if (not all(isinstance(r, dict) and type(r.get("linked")) is int and r["linked"] >= 0
                and _repository(r.get("path")) for r in repos)
            or len({r["path"] for r in repos}) != len(repos)
            or not all(_repository(key) and "/" not in key for key in misplaced)
            or len(set(misplaced)) != len(misplaced)
            or not {r["path"] for r in repos if "/" not in r["path"]}.issubset(misplaced)
            or not all(_tree(w) for w in trees)):
        return False, {"reason": "inconsistent Git inventory"}
    linked = Counter(w["repository"] for w in trees)
    if linked != Counter({r["path"]: r["linked"] for r in repos}):
        return False, {"reason": "worktree ownership mismatch"}
    if len({w["path"] for w in trees}) != len(trees):
        return False, {"reason": "duplicate worktree records"}
    absent = len(absent_targets(report, node, targets))
    review = sum(bool(review_reasons(w)) for w in trees)
    return not (report["errors"] or report["misplaced"] or review or absent), dict(
        repositories=len(repos), linked=len(trees), review=review, unregistered_targets=absent,
        misplaced=len(report["misplaced"]), errors=len(report["errors"]))


def active_targets(store, name):
    if store is None:
        return set()
    return {a["workspace"] for a in store.active() if a["machine"] == name and a.get("workspace")}


def previous(path):
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    findings = data.get("home_findings", {}) if isinstance(data, dict) else None
    if not isinstance(findings, dict) or not all(
            isinstance(row, dict) and isinstance(row.get("since"), dict) for row in findings.values()):
        raise ValueError("invalid prior home inventory")
    return findings


def track(nodes, samples, prior, now):
    """Only a complete current observation can close a finding."""
    result = {}
    for name, node in nodes.items():
        worker = node.get("worker_name", name)
        old = prior.get(name, {})
        since = old.get("since", {}) if old.get("worker") == worker else {}
        sample = samples.get(name, {})
        report = sample.get("home")
        _, summary = home_status(report, node, now)
        known = sample.get("worker") == worker and summary.get("errors") == 0
        if known:
            names = [e["name"] for e in report["strays"]] + report["skill_roots"]
            since = {n: since.get(n, now) for n in names}
        result[name] = dict(worker=worker, current=known, since=since)
    return result


def collect(routes, *, plan=False, store=None):
    expected_targets = {name: active_targets(store, name) for name in routes.nodes}
    registrations = routes.config.get("registrations", {})

    def worker(name):
        node = routes.nodes[name]
        try:
            report = routes.request(name, "hygiene", args={"plan": plan}, timeout=60)
            now = time.time()
            if (not isinstance(report, dict) or report.get("worker") != node.get("worker_name", name)
                    or report.get("os") not in ("Linux", "Darwin")
                    or ("os" in node and report["os"] != node["os"])
                    or not _current(report, node, now)):
                return {"passed": False, "error": "missing, wrong or stale worker inventory"}
            protected = report.get("os") == "Darwin"
            if protected and report.get("session_policy") != desktop.SESSION_POLICY:
                return {"passed": False, "error": "missing desktop protection evidence"}
            if not report["errors"]:
                if not isinstance(report.get("sessions"), list):
                    report["errors"].append("missing session evidence")
                if not protected and (type(report.get("cache_kib")) is not int or report["cache_kib"] < 0):
                    report["errors"].append("missing cache evidence")
            for entry in report.get("sessions", []):
                if not isinstance(entry, dict):
                    raise ValueError("invalid session evidence")
                if protected:
                    entry["expiry"] = "protected"
                else:
                    entry["expiry"] = expiry(entry, registrations.get(entry["identity"], {}), now)
            home_ok, home = home_status(report.get("home"), node, now)
            expected = expected_targets[name]
            projects_ok, projects = project_status(report, node, now, expected)
            report["summary"] = dict(home=home, projects=projects)
            report["passed"] = home_ok and projects_ok
            return report
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
            return {"passed": False, "error": type(exc).__name__}

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip(routes.nodes, pool.map(worker, routes.nodes)))


def status(report):
    summary = report.get("summary")
    if not summary:
        return "unknown"
    if (report.get("errors") or summary["home"].get("errors")
            or "reason" in summary["home"] or "reason" in summary["projects"]):
        return "partial"
    return "pass" if report["passed"] else "review"


def table(reports):
    """One row per configured worker. Missing evidence never appears as a zero."""
    rows = [("Worker", "Status", "Strays", "Skills", "Repos", "Linked", "Misplaced", "Review", "Absent", "Errors")]
    for name, report in sorted(reports.items()):
        summary = report.get("summary", {})
        home, projects = summary.get("home", {}), summary.get("projects", {})
        state = status(report)
        counts = [home.get("strays"), home.get("skill_roots")]
        counts.extend(projects.get(k) for k in ("repositories", "linked", "misplaced", "review",
                                                 "unregistered_targets", "errors"))
        rows.append((name, state, *("-" if n is None else str(n) for n in counts)))
    widths = [max(map(len, column)) for column in zip(*rows)]
    return "\n".join("  ".join(value.ljust(width) if i < 2 else value.rjust(width)
                                for i, (value, width) in enumerate(zip(row, widths))) for row in rows)
