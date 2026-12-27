"""Synthetic dashboard data. No provider, filesystem or network access."""
import time
import uuid


def sample(history):
    now = time.time()
    machines = {}
    for name, slots, occupied, memory, load in (
            ("atlas", 8, 6, 18624, 4.6), ("birch", 6, 3, 13510, 2.1),
            ("cobalt", 4, 4, 6144, 3.8), ("delta", 8, 2, 44032, 1.4),
            ("ember", 6, 0, 29388, 0.2)):
        state = "full" if occupied == slots else "busy" if occupied else "idle"
        machines[name] = dict(machine=name, role="worker", os="Linux", state=state, slots=slots,
                              occupied=occupied, active=0, queued=0, load=load, available_mib=memory,
                              reserve_mib=1024, spare_mib=memory-1024, pending_mib=0, default_mib=8192,
                              at=now-2, current={"codex": "0.180.0"}, latest={"codex": "0.180.0"},
                              pools=[dict(harness="codex", model="gpt-6.3", free=slots-occupied)])
    machines["studio"] = dict(machine="studio", state="initiator-only", role="initiator-only")
    tasks = []
    flows = [("release-review", "Scout", "orbit", "studio"),
             ("index-rebuild", "Piper", "catalog", "atlas"),
             ("api-migration", "Scout", "gateway", "studio")]
    assignments = [
        (0, "atlas", "review", "running"), (1, "birch", "build", "running"),
        (2, "cobalt", "audit", "queued"), (0, "delta", "review", "running"),
        (1, "atlas", "test", "running"), (0, "cobalt", "review", "running"),
        (2, "birch", "refactor", "running"), (0, "atlas", "review", "running"),
        (1, "cobalt", "build", "running"), (2, "delta", "audit", "running"),
        (2, "atlas", "refactor", "running"), (0, "cobalt", "review", "running"),
        (0, "birch", "review", "queued"), (1, "atlas", "validation", "running"),
        (0, "atlas", "plan", "succeeded"), (1, "birch", "plan", "succeeded"),
        (2, "delta", "plan", "succeeded"), (1, "cobalt", "test", "failed")]

    def identity(index):
        return uuid.uuid5(uuid.NAMESPACE_URL, f"rally.demo/{index}").hex

    for i, (flow, worker, kind, state) in enumerate(assignments):
        if not history and state in ("succeeded", "failed"):
            continue
        workflow, agent, project, source = flows[flow]
        started = now - (147 + 104 * i)
        settings = dict(harness="codex", model="gpt-6.3", effort="ultra", fast=True, persistent=True)
        scope = "read-only" if kind in ("review", "audit", "plan") else "worktree"
        row = dict(id=identity(i), project=project, mib=8192, kind=kind, target=worker, created=started-4,
                   source=source, state=state, phase=state, workflow=workflow, orchestrator=agent,
                   scope=scope, **settings)
        if kind != "plan":
            row["parent_task"] = identity(14 + flow)
        if state == "queued":
            machines[worker]["queued"] += 1
            if worker == "cobalt":
                row.update(blocker="All four execution slots are occupied.",
                           fallback="Retrying on the selected worker as slots become available.")
        else:
            row.update(started=started, machine=worker, generation=1,
                       verification=dict(confined=True, resumable=True, version="0.180.0", settings=settings))
            if state == "running":
                machines[worker]["active"] += 1
            else:
                row.update(finished=started+48)
                if state == "failed":
                    row.update(blocker="The harness exited before returning a result.")
        tasks.append(row)
    return dict(machines=machines, tasks=tasks, unavailable={})
