# Moving to Rally

Keep the canonical clone at `~/projects/rally/Rally` and its linked
checkouts under `~/projects/rally/worktrees/`. Rally reads peer state from
`~/.local/state/rally/` and pinned releases from
`~/.local/share/rally-tools/releases/`.
Roll out [direct peer delivery](peers.md). Ask instruction owners
to retire older guidance at its source. Replace old `submit PROFILE` calls with
`tools/rally submit --project sample --task "Check the change"`. Keep old
receipts and reconcile any pending mailbox submissions with the original
desk store before creating new orders.

Schedule a quiet cutover. Protect the private configuration, previous
launcher release, worktrees and service evidence. Stop old producers and
confirm there are no queued or active attempts under an incompatible
protocol. Never terminate a user session or discard pending work as part
of migration. Where a long-lived attempt prevents the change, continue
observing it with its original service until it drains.

## Changing existing paths

1. Record the current revision, service files, linked checkouts, private
   configuration and open task IDs. Keep a rollback copy on the same host.
2. Point the existing clone at the renamed Rally repository.
   Move the clone and linked checkouts together. Use `git worktree repair`
   with the new absolute paths and check each worktree before resuming.
3. Pause the receiver and meter when safe. Move the existing peer state
   directory intact, including the database, its sidecar files, outbox,
   meter and inputs. Never initialize a second task store. Preserve the
   admission and session records for existing work.
4. Update the service working directories, config paths, launchers,
   meters, tool links and any registered instruction sources. Verify
   the new release before pointing the CLI and receiver at it.
5. Start the meter and receiver. Check `rally load`, `rally list` and
   existing task IDs from a second peer. Keep any compatibility paths
   needed by running work until its owner confirms they can be retired.

## Consumer inventory

The table covers the retired Python entry points and their support modules.
Old modules are listed by basename without the Python extension.
Compare the previous revision with the target using the commands below.
The repository checks cover the tracked producers. Also check
private scripts, job bodies, crontabs, scheduler exports,
instruction sources and installed helpers on every machine.

| Previous consumers and modules | Replacement or disposition |
| --- | --- |
| Session gate and registration callers. `session_gate`, `fh_sessions`, `fh_session_names`, `fh_session_profile`, `fh_launch_profile`, `fh_harness_ids`, `fh_conversations` | Submit a direct Rally order. The engine binds run, session and generation. Use `status` and the worker's measured scope. Existing sessions remain protected. |
| Launch records and hand receipts. `fh_lanes`, `fh_dispatch`, `fh_evidence`, `fh_tickets` | Store history, launch effects and the generated recorder projection. Gate the private recorder with [record_guard.py](../tools/record_guard.py). |
| Registration and index publishers. `compile_capability_index`, `generate_manifest`, `fh_capabilities`, `fh_coverage`, `fh_discovery`, `fh_distribution`, `fh_installations`, `fh_material` | Declare actual capabilities and registrations on the destination and mirror them for desk probes. Static indexes and distribution snapshots confer no authority. |
| Scheduled maintenance. `groom_sessions`, `fh_groom`, `fh_groom_journal`, `fh_groom_probe`, `legacy_watchdog`, `fh_schedule`, `fh_duties` | Replace old jobs with the [watchdog](supervision.md) and [reviewed requests](../automations/dispatcher/README.md). Daily hygiene is read-only. Additive repairs run in the service cycle. |
| Observation and notifications. `collect_conformance`, `monitor_conformance`, `verify`, `fh_desk`, `fh_desk_checks`, `fh_machine_checks`, `fh_project_checks`, `fh_alerts`, `fh_issue_alerts`, `fh_scan`, `fh_report`, `fh_payload` | Use `conformance`, private cycle evidence and [offline evaluations](evaluations.md). Old project-layout scoring and outbound alert integrations are retired. Optionally monitor the JSON exit status. |
| Layout and policy helpers. `fh_clones`, `fh_exceptions`, `fh_roots`, `fh_schema`, `fh_spec`, `version` | Use the exact linked checkout layout, fixed write grants, live target policy and verified Git revision. Migrate custom exception paths before switching. No unreviewed extra grants carry forward. |
| Recovery drill. `check_takeover` | Run the restart, registration and two-worker exercises. Preserve historical records in private archives. |

The old HTML copies, setup plan and superseded forms are removed. The
[specification](../SPEC.md), [bundled operator skills](../skills/bundled/README.md)
and [templates](../templates/README.md) are the maintained instructions.
Run from a reviewed checkout with `PREVIOUS` set to the previous commit.

```sh
git diff --name-status "$PREVIOUS" HEAD -- tools tests templates skills automations
git grep -nE 'tmux (new|send)|fh[-_]run|lane_record|session_gate|legacy_watchdog' -- automations templates skills skill
python3 -I tools/job_lint.py automations/dispatcher/submit.job
python3 -S -m unittest tests.test_migration tests.test_job_lint tests.test_provider
```

## Change sequence

1. Inventory every scheduled request, authority, target and old producer.
   Pause those requests and disable the previous service trigger. Verify
   the old scheduler cannot independently start another loop.
2. Preserve an online SQLite backup using the standard library backup
   API. Keep the source database, WAL, effects and checkpoint vault intact.
   Resume on the same private state directory. The schema change adds
   tables and preserves the task, attempt and effect columns.
3. [Configure peer delivery](peers.md) on all members. Keep each
   worker's own private SQLite store, harness observations and meter.
   [Configure the recorder guard, meter and routes](../tools/dispatcher/README.md).
   Have the guarded helpers refuse old launchers, direct worker permit
   creation by other producers and unrecorded terminal commands. Keep
   previous releases for recovery. Remove their launch authority.
4. [Roll out and verify](rollout.md) every machine. Verify peer order
   delivery with the automation service offline. Supply the
   [Rally guide](instructions.md) through the harness's own integration.
   Use `tools/rally instructions --check` to look for conflicting older guidance.
   Replace each scheduled launch body with a JSON order.
   Validate each body with `tools/job_lint.py` before enabling it.
5. Register the single watchdog. Start the loop, test crash recovery,
   inspect all workers, verify registration and complete a disposable
   provider proof. Check the store's generated history and run live
   conformance. Only then resume recurring submissions.

## Rollback

Pause direct and scheduled submissions, run `dispatch stop` and wait for
both service flags to be false. Keep the database and all in-flight work. The
[rollback exercise](evaluations.md) checks preserved state and reconciliation
across the schema transition. It cannot establish external compatibility.
Follow the [release rollback](rollout.md) for a compatible deployment.
Where only the earlier, unguarded launcher is available, leave new work
paused. Repair forward and verify the guard before admitting another task.
