# Delegate work across Rally workers

An orchestrator is an external agent using the [ordinary peer CLI](requests.md).
It can run on an initiator-only machine. Each worker accepts and tracks
its own tasks. No central scheduler, extra authority or shared database
is required.

Use `rally` after installation or `tools/rally` from a checkout.

For a plan that waits for verified dependencies, use [private coding workflows](coding.md).
The labels below are also available on independent orders.

## Link related orders

For a release review, one agent might ask one worker to check migration
steps and another to check rollback instructions. Use a common workflow
ID and a distinct request key for each order.

| Optional field | Meaning |
| --- | --- |
| `--orchestrator` | Agent label, 1–64 characters. Begin with a letter or digit. Letters, digits, single spaces, apostrophes, dots, underscores and hyphens are allowed. |
| `--workflow` | Short ID, 1–96 characters. Start with an ASCII letter or digit and use ASCII letters, digits, dots, underscores, plus signs or hyphens. |
| `--parent-task` | Parent Rally task ID, 32 lowercase hex characters. Omit it when there is no parent. |

These fields are visible to the fleet. Keep labels free of private details.
A parent ID is a reference. Rally does not look it up, wait for it to
finish or change task ownership. The agent handles any dependencies.

## Submit and track

Before calling Rally, generate and save a unique 32-character lowercase
hex request key for each order. In this example `migration_key` and
`rollback_key` are the saved keys and `parent_id` is a task ID returned
by Rally. Use the same originating machine and project context throughout.

```sh
rally submit --project sample --target node-a --scope read-only \
  --orchestrator reviewer --workflow release-7 --parent-task "$parent_id" \
  --key "$migration_key" --task "Check the migration steps for missing prerequisites."

rally submit --project sample --target node-b --scope read-only \
  --orchestrator reviewer --workflow release-7 --parent-task "$parent_id" \
  --key "$rollback_key" --task "Check how to roll back an interrupted migration."

rally list --workflow release-7 --orchestrator reviewer --all
```

Either list filter works alone. With both, each field must match exactly.
Save each receipt's `ids` with the request key and target. One `--agents N`
order creates N tasks on a single worker under one key. A workflow spanning
workers consists of independent orders.

## Recover and collect

1. If one receipt is missing, keep the accepted tasks running. Use
   `rally receipt "$rollback_key"` for the uncertain order. Never
   regenerate its key or move it to another worker to resolve uncertainty.
2. Follow each committed ID with `rally wait "$task_id" --timeout 600`.
   On timeout, keep that ID and check again. Use `rally status "$task_id"`
   for a snapshot of the blocker and verification evidence. Check
   `unavailable` in fleet listings before assuming a task is missing.
3. At the origin, set `private_dir` to an existing private directory and
   [save each review](requests.md#save-a-review) with
   `rally result "$task_id" --output "${private_dir:?}/$task_id.md"`.
   Rally checks each digest and reports whether the new file was created.
   Combine the findings privately, retaining each task ID. Report missing
   or failed reviews separately. A label grants no access to another
   origin's private results.

Use a separate [wait](requests.md#wait-for-a-task) for each task. For
example, an orchestrator can run this for each saved ID and record the
exit code with the JSON reply. Keep these replies private because the
origin may receive saved-session details.

```sh
code=0
reply=$(rally wait "$task_id" --timeout 600) || code=$?
case "$code" in
  0)   printf '%s\n' "Task $task_id succeeded" ;;
  124) printf '%s\n' "Check $task_id again later" ;;
  130) printf '%s\n' "Stopped watching $task_id" ;;
  *)   printf '%s\n' "Inspect the outcome of $task_id" ;;
esac
```

The wait command never resends a task. A successful result says the
worker committed the outcome. A draining session can still occupy a slot.
