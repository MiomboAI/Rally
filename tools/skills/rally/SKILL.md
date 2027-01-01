---
name: rally
description: Use Rally when deciding where to run tracked fleet work, launching a coding harness on another machine, or following a delegated workflow. Use for requests like “which workers are free?”, “send this review to that machine”, “split this across workers”, or “why is my fleet task queued?”.
---

# Rally

Use `rally` from PATH. If absent, resolve this file through symlinks and use
`Path(skill_file).resolve().parents[2] / "rally"`. Run `rally instructions --guide`
for the bundled guide and `rally submit --help` for supported settings.

- **Inspect or plan.** Check `rally load` for worker capacity and blockers,
  and `rally list` for active work. Report any missing coverage in `unavailable`.
  Preview placement with `rally preflight --project "$project" --human`.
  Keep ordinary local work local.
- **Dispatch.** A direct fleet order authorizes submission from any enrolled
  peer. Use `rally submit --project "$project" --task "$brief"`. Add
  `--target "$worker"` for a named worker or omit it for automatic placement.
  Preserve requested settings. Use `--scope read-only` for reviews.
- **Coordinate.** Use `--agents N` for independent copies on one worker.
  Submit distinct briefs or destinations separately. Group related tasks
  with `--workflow "$workflow"` and track them with
  `rally list --workflow "$workflow" --all`. Keep private data out of shared labels.
- **Share one order.** When multiple desks may send the same work, run
  `rally preflight --share` once with the intended settings. Save the
  `work_id` before submitting. Use `--work-id "$work_id"` from the first
  submit on every desk. Query `rally work "$work_id"` for all task IDs
  and states on the pinned worker. Never mint a second ID to recover.
- **Hand off.** Only when authorized, the current owner offers a group with
  `rally handoff "$task_id" --to "$peer"`. The recipient checks status
  and uses `rally handoff "$task_id" --accept "$offer_id"` within 15 minutes.
  Until then the owner can use `--revoke "$offer_id"`. Follow `owner` for
  corrections or task cancellation. Private results stay with `source`.
  An orchestrator label grants no control.
- **Confirm.** Save the request ID and all task IDs. On the sender,
  `rally job "$request_id" --human` observes the group without sending
  work. Inspect `guidance` to distinguish waiting, checking and owner
  action. Add `--follow` to wait for the group. Recover uncertain
  delivery with `rally receipt "$request_id"` from the same machine and
  project context. Never duplicate a pending order. Check `rally status "$task_id"`
  for the phase and verified settings before reporting execution. Surface
  blockers and the active fallback immediately. Automatic orders can
  move before reservation. Use the same IDs. Correct a queued checkout
  on the current owner's peer with `rally amend "$task_id" --repo NAME`.
  Use `rally wait "$task_id"` to wait for completion. Timeout leaves the
  task running. Fetch a returned file with `rally result "$task_id" --output "$new_file"`.
- **Follow up.** Use `rally inbox --human` on the original sender for
  questions and results. Check `unavailable` and continue with `--before`.
  Only on request, archive a reviewed outcome with `rally inbox --ack "$task_id"`.
  Find it again with `rally inbox --archived --human`.
  Read `activity` alongside the actual task state. Silence never proves exit.
  Use `rally load --human` to distinguish host limits from sustained pressure.
  `rally verify --workers` checks receivers only, with separate read access.
