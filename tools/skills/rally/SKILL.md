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
- **Confirm.** Save the request ID and all task IDs. On the sender,
  `rally job "$request_id" --human` observes the group without sending
  work. Inspect `guidance` to distinguish waiting, checking and owner
  action. Add `--follow` to wait for the group. Recover uncertain
  delivery with `rally receipt "$request_id"` from the same machine and
  project context. Never duplicate a pending order. Check `rally status "$task_id"`
  for the phase and verified settings before reporting execution. Surface
  blockers and the active fallback immediately. Automatic orders can
  move before reservation. Use the same IDs. Correct a queued checkout
  at the origin with `rally amend "$task_id" --repo NAME`.
  Use `rally wait "$task_id"` to wait for completion. Timeout leaves the
  task running. Fetch a returned file with `rally result "$task_id" --output "$new_file"`.
