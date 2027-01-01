# Rally fleet instructions

Use Rally for work sent to fleet workers. Every enrolled peer can send
orders and inspect fleet activity. Only workers receive and run tasks.
Local development stays independent. The user's order is sufficient
authority to dispatch. Send it directly to the worker through Rally
without a profile, template or coordinator. Never launch fleet tasks
through direct SSH or an internal launch helper.

An orchestrator can use this guide directly or load the Rally skill at
`tools/skills/rally/SKILL.md`. The orchestrator keeps its own instructions.
Use the installed `rally` command or `tools/rally` from the checkout.
Run `rally doctor` for local setup issues and `rally load` for current
roles and capacity.

```sh
rally load
rally preflight --project sample --target node-a --scope read-only --human
rally submit --project sample --target node-a --scope read-only \
  --task "Review the deployment instructions for missing steps."
rally list
rally status "$task_id"
rally inbox --human
rally wait "$task_id" --timeout 300
```

- Replace the example project, worker and task. Omit `--target` for
  automatic placement. Use `--input DIRECTORY` for a private packet,
  `--scope worktree` for edits, or `--agents N` for independent tasks
  on one worker. Send separate orders to different workers.
- Use `rally preflight` for a read-only preview. If an order needs a
  repository selector, use `rally amend "$task_id" --repo NAME` at its
  current owner before launch. Automatic placement can change workers before
  the first reservation. Follow the same task IDs.
- Keep explicit model, effort, speed and session settings intact.
  Defaults are the best current model and maximum effort. Workers check
  harness currency, resources and confinement at launch. Surface blockers
  and active recovery steps promptly. Never downgrade an order or change
  an explicit target.
- Save the request ID and every committed task ID. On an uncertain
  reply, run `rally receipt "$request_id"` from the original
  machine and project context. Never resubmit an uncertain order under
  another key. Check status for verified execution and effective settings.
- Several desks can send and follow work directly. If multiple desks
  may submit the same order, run `rally preflight --share` once with
  its placement settings. Preserve the returned `work_id`. Include
  `--work-id "$work_id"` from the first submit and on every retry.
  Use `rally work "$work_id"` to check every task on its pinned worker.
  Each fresh ID describes separate work.
- For an authorized handoff, the owner runs `rally handoff "$task_id" --to "$peer"`.
  The recipient checks `rally status "$task_id"` and runs
  `rally handoff "$task_id" --accept "$offer_id"` within 15 minutes.
  Until then the owner can use `--revoke "$offer_id"`. The group stays
  on its worker. Follow `owner` for corrections and cancellation and
  `source` for private results. Labels do not grant access.
- An orchestrator can tag orders with `--workflow ID`, `--orchestrator NAME`
  and `--parent-task TASK_ID`. Use `rally list --workflow ID --all`
  to include finished work. Follow the returned `before` cursor with
  `--before` until it is null. Check `unavailable` for missing workers.
- The sender inbox indexes questions and results without opening them.
  Check `unavailable` before describing coverage. Read `activity` beside
  `state`. A quiet session can still be working and keeps its slot.
- Check current host limits with `rally load --human`. Review `diagnostics`
  for sustained pressure. On an authorized peer, `rally verify --workers`
  checks receiver releases. Check sender-only CLIs on their own devices.
- Preserve existing work and sessions during administration. Interact with a running task
  only through explicit operator actions on a verified current attempt
  on a supported worker. Use Rally for fleet launches. Keep credentials
  on their own machines and private data out of shared labels.
