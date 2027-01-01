"""Synthetic dashboard data. No provider, filesystem or network access."""
import math
import time
import uuid

from . import queue_reasons, resource_diagnostics, resources


def _recent(row):
    """Synthetic resource observations end at exactly the displayed current sample."""
    samples = []
    for n in range(60, -1, -1):
        drift = math.sin(n / 9) + 0.45 * math.sin(n / 2) + 0.22 * math.sin(n * 3)
        samples.append(dict(at=row["at"] - 15 * n,
                            cpu_pct=round(max(0, min(100, row["cpu_pct"] + 14 * drift)), 1),
                            load=round(max(0, row["load"] + 0.7 * drift), 2),
                            available_mib=round(row["available_mib"] + 2150 * math.sin(n / 8) - 320 * drift),
                            swap_used_mib=round(row["swap_used_mib"] * (1 + 0.22 * math.sin(n / 6))),
                            occupied=max(0, min(row["slots"], row["occupied"] + round(drift)))))
    return samples


def sample(history):
    now = time.time()
    machines = {}
    for name, slots, occupied, memory, load, cpu, total, swap, remaining in (
            ("desktop-1", 8, 6, 18624, 4.6, 62, 32768, 684, 73),
            ("home-pc-1", 6, 3, 13510, 2.1, 37, 16384, 246, 0),
            ("office-pc", 4, 4, 6144, 3.8, 92, 16384, 3200, 21),
            ("laptop-1", 8, 2, 44032, 1.4, 23, 65536, 0, 86),
            ("home-server", 6, 0, 29388, 0.2, 5, 32768, 0, 95)):
        state = "full" if occupied == slots else "busy" if occupied else "idle"
        provider = dict(harness="codex", model="gpt-6.3", free=slots-occupied if remaining else 0,
                        reserved=occupied, quota_pct=remaining, quota_at=now-28, quota_until=now+62,
                        quota_resets_at=now+5400, weekly_pct=max(remaining, 70), weekly_resets_at=now+302400)
        if name == "desktop-1":
            provider.update(worker_share=slots, provider_slots=16)
        else:
            provider.update(local_limit=slots)
        if not remaining:
            provider.update(blocker="Subscription window exhausted")
        if name == "laptop-1":
            provider.update(registration_warning="An optional skill needs review.")
        row = dict(machine=name, role="worker", os="Linux", state=state, slots=slots,
                   occupied=occupied, active=0, queued=0, load=load, available_mib=memory,
                   reserve_mib=1024, spare_mib=memory-1024, pending_mib=0, default_mib=8192,
                   total_mib=total, swap_used_mib=swap, swap_total_mib=4096, cpu_pct=cpu,
                   cpus=slots, max_load=slots, cpu_pressure_pct=round(cpu / 10, 1),
                   memory_pressure_pct=round(swap / 500, 1), io_pressure_pct=0.4,
                   at=now-2, current={"codex": "0.180.0"}, latest={"codex": "0.180.0"},
                   pools=[provider])
        row["resource_history"] = _recent(row)
        row["probe_until"] = now + 60
        row["host_gate"] = resources.host_gate(row, now=now)
        window = resource_diagnostics.Window()
        for observation in row["resource_history"][-3:]:
            trend = window.observe(row | observation, now)
        row["diagnostics"] = resource_diagnostics.describe(row, trend, now=now)
        row["resource_notes"] = resource_diagnostics.explain(row, row["diagnostics"])
        machines[name] = row
    machines["my-macbook"] = dict(machine="my-macbook", state="initiator-only", role="initiator-only")
    tasks = []
    flows = [("release-review", "Scout", "orbit", "my-macbook"),
             ("index-rebuild", "Piper", "catalog", "desktop-1"),
             ("api-migration", "Scout", "gateway", "my-macbook")]
    assignments = [
        (0, "desktop-1", "review", "running"), (1, "home-pc-1", "build", "running"),
        (2, "office-pc", "audit", "queued"), (0, "laptop-1", "review", "running"),
        (1, "desktop-1", "test", "running"), (0, "office-pc", "review", "running"),
        (2, "home-pc-1", "refactor", "running"), (0, "desktop-1", "review", "running"),
        (1, "office-pc", "build", "running"), (2, "laptop-1", "audit", "running"),
        (2, "desktop-1", "refactor", "running"), (0, "office-pc", "review", "running"),
        (0, "home-pc-1", "review", "queued"), (1, "desktop-1", "validation", "running"),
        (0, "desktop-1", "plan", "succeeded"), (1, "home-pc-1", "plan", "succeeded"),
        (2, "laptop-1", "plan", "succeeded"), (1, "office-pc", "test", "failed")]

    def identity(index):
        return uuid.uuid5(uuid.NAMESPACE_URL, f"rally.demo/{index}").hex

    for i, (flow, worker, kind, state) in enumerate(assignments):
        if not history and state in ("succeeded", "failed"):
            continue
        workflow, agent, project, source = flows[flow]
        started = now - (4520 if i == 3 else 147 + 104 * i)
        settings = dict(harness="codex", model="gpt-6.3", effort="ultra", fast=True, persistent=True)
        scope = "read-only" if kind in ("review", "audit", "plan") else "worktree"
        row = dict(id=identity(i), project=project, mib=8192, kind=kind, target=worker, created=started-4,
                   source=source, owner=source, state=state, phase=state, workflow=workflow, orchestrator=agent,
                   scope=scope, **settings)
        if i == 0:
            row.update(automatic=True, moved_from="office-pc",
                       handoff=dict(sender=source, recipient="laptop-1", state="accepted", resolved_at=now-45))
            row["owner"] = row["handoff"]["recipient"]
        if i == 1:
            row.update(work_id=f"w1:{worker}:{identity(80)}:{identity(81)}",
                       handoff=dict(sender=source, recipient="my-macbook", state="pending", expires_at=now+600))
        if i == 12:
            row.update(revisions=1)
        if kind != "plan":
            row["parent_task"] = identity(14 + flow)
        if state == "queued":
            machines[worker]["queued"] += 1
            row.update(blocker="no eligible worker")
            if worker == "office-pc":
                row.update(reason_codes=["session_limit", "memory"],
                           rejected={worker: ["All four execution slots are occupied.",
                                               "The task needs 8 GiB of RAM and only 5 GiB is spare."]},
                           fallback="Retrying on the selected worker as slots become available.")
            else:
                row.update(reason_codes=["provider_limit"], rejected={worker: ["Subscription window exhausted"]},
                           provider_wait=dict(cause="quota", observed_at=now-28, valid_until=now+62, reset_at=now+5400),
                           fallback="Checking for fresh quota on the next worker cycle.")
        else:
            row.update(started=started, machine=worker, generation=1,
                       verification=dict(confined=True, resumable=True, version="0.180.0", settings=settings,
                                         scope=scope, execution="supervised process"))
            if state == "running":
                machines[worker]["active"] += 1
                if i == 0:
                    row.update(activity=dict(version=1, signal="review"))
                elif i == 1:
                    row.update(capture_changes=True, activity=dict(version=1, signal="question"))
                else:
                    quiet = {3: 4120, 5: 480}.get(i, 5 + i)
                    row.update(activity=dict(version=1, signal="cpu" if i == 4 else "terminal",
                                             observed_at=now - 2, last_activity_at=now - 2 - quiet, valid_until=now + 88))
            else:
                row.update(finished=started+48)
                if state == "failed":
                    row.update(blocker="The harness exited before returning a result.")
        tasks.append(queue_reasons.progress(row))
    return dict(machines=machines, tasks=tasks, unavailable={})
