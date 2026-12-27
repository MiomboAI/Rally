"""Private, read-only project migration plans derived from the hygiene scan."""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import PurePosixPath

from . import hygiene


def reservations(store):
    """Include pending work and draining attempts even after completion."""
    result = defaultdict(set)
    for row in store.rows("""
            SELECT job, state FROM task WHERE state IN ('queued', 'running', 'held')
            UNION ALL
            SELECT task.job, 'draining' FROM draining JOIN attempt USING(run)
            JOIN task ON task.id=attempt.task"""):
        job = json.loads(row["job"])
        for machine in job["targets"]:
            result[machine, job["project"]].add(row["state"])
    return result


def _project(path):
    parts = PurePosixPath(path).parts
    return parts[-3] if len(parts) >= 4 and parts[-2] == "worktrees" else None


def plan(report, node, targets, busy):
    """Return observations and holds, never an authorization or executable commands."""
    summary = report.get("summary", {})
    result = dict(passed=report["passed"], summary=summary, projects=[])
    if not summary or "reason" in summary["projects"]:
        return dict(result, status="unknown", error=report.get("error", "invalid project evidence"))
    result["errors"] = report["errors"]
    result["status"] = hygiene.status(report)
    if node.get("os") == "Darwin":
        return dict(result, protected=True)

    absent = hygiene.absent_targets(report, node, targets)
    result["unregistered_targets"] = absent
    roots = {r["path"]: r for r in report["repositories"] if "/" not in r["path"]}
    trees = defaultdict(list)
    affected = set(report["misplaced"])
    for tree in report["worktrees"]:
        project = tree["repository"].split("/")[0]
        trees[project].append(tree)
        if hygiene.review_reasons(tree):
            affected.add(project)
    affected.update(filter(None, map(_project, absent)))
    for project in sorted(affected):
        holds = []
        item = dict(project=project, holds=holds, review=[], linked=len(trees[project]),
                    targets=sorted(path for path in targets if _project(path) == project),
                    reservations=sorted(busy.get(project, ())))
        if result["status"] == "partial":
            holds.append("incomplete inventory")
        if item["reservations"]:
            holds.append("reserved project")
        if item["targets"]:
            holds.append("check order dependencies")
        if project in report["misplaced"]:
            root = roots.get(project, {})
            item["misplaced"] = project
            if root.get("candidate"):
                item["candidate"] = root["candidate"]
            else:
                holds.append(root.get("hold", "incomplete checkout evidence"))
            if root.get("linked"):
                holds.append("preserve linked checkout references")
        for tree in trees[project]:
            reasons = hygiene.review_reasons(tree)
            if reasons:
                item["review"].append(dict(repository=tree["repository"], path=tree["path"],
                                           locked=tree["locked"], reasons=reasons))
        if item["review"]:
            holds.append("verify worktree records")
        if any(tree["locked"] for tree in trees[project]):
            holds.append("locked worktree")
        result["projects"].append(item)
    return result


def collect(config, reports, store):
    reserved = reservations(store)
    pending = [store.get(item["id"])["job"] for item in store.queue()]
    return {name: plan(reports[name], node, hygiene.active_targets(store, name) |
                       {job["targets"][name] for job in pending if isinstance(job.get("targets"), dict)
                        and name in job["targets"] and not job.get("order_id")},
                       {project: states for (machine, project), states in reserved.items() if machine == name})
            for name, node in config["nodes"].items()}
