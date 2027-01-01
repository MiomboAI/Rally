# Order work and follow results with Rally

Every [peer](peers.md) can send orders and see fleet activity. Only workers
receive orders and execute tasks. An initiator-only peer needs the CLI and
roster, including on a desktop with native execution disabled. No receiving
service or coordinator is required to initiate work or inspect the fleet.

These examples use the installed `rally` command. From a checkout, use
`tools/rally` or `python3 -I tools/request.py` with the same arguments.
Run `rally` for an overview and `rally submit --help` for task options.

## Send a task

```sh
rally load --human
rally submit --project sample --task "Implement the retry limit in the importer."
```

Include `--target node-a` (or `--machine node-a`) to require that destination.
Without a target, Rally checks fleet load, chooses a worker and saves its
choice before sending. The destination checks its own capacity before each
launch. For three independent tasks on three specific machines, run three
orders with those targets. Each returns its own request and task IDs.

To group related orders, add `--workflow sample-review` and optionally
`--orchestrator reviewer`. Use `--parent-task "$parent_id"` to link a
child to an existing task. These labels are visible to all peers. See
[agent workflows](orchestration.md) for exact formats and recovery.

When multiple desks may send **one** order, [share a work ID](orchestration.md#share-one-order)
from a single `rally preflight --share`. Include `--work-id "$work_id"`
on every submission. The worker returns the original task IDs on a
match. Run `rally work "$work_id"` anywhere to read the whole group's
public state without submitting anything. A local request key alone
protects retries from just that sender.

A confined lane uses its originating project. Inside a project directory,
Rally infers the project slug. Elsewhere, supply `--project` or configure a default.
A Linux worker creates a linked worktree from its local canonical checkout.
Edits use a private Git index and branch tip. Use the [worker inspection
commands](worktree-git.md) to see commits, staged changes and diffs.
[Native macOS](native-macos.md) workers also create a fresh linked checkout
for each worktree order. Use `--repo NAME` if the project contains
multiple repositories. For a single task, `--worktree NAME --branch BRANCH`
selects an existing linked checkout on that branch. No launch helper, remote
shell, per-project configuration or separate approval is required.

## Check an order before submitting

```sh
rally preflight --project sample --scope read-only --mib 2048 --human
rally preflight --project sample --repo sample --target node-a --human
```

Use the same placement options as `submit`. The brief is optional. Rally
sends only the project and placement hints to workers, checks any input
locally, and leaves the outbox and queues untouched. A named target limits
the query to that worker. Exit 0 means at least one match is ready for a
task now. Exit 1 means blocked or invalid. The check reserves no resources.
Agents in a group can start at different times.

The preview distinguishes checkout ambiguity, model and capability
availability, memory, worker slots, load and provider limits. It reports
the best compatible destination even when it is busy. The destination
checks again on submission and before launch. A queued receipt can carry
a blocker immediately. A worker with multiple canonical clones needs
`--repo NAME` to identify one.

### Why Rally chose a worker

In JSON, `target` names the proposed worker and `selection` explains the
choice. A named target returns `pinned` when eligible. Automatic selection
returns `only_match` if just one worker qualifies. If several qualify,
Rally reports the first check that separated the chosen worker from the
next candidate in the actual ranking.

| Selection | What decided the choice |
| --- | --- |
| `ready` | All checks passed here while the next candidate was waiting. |
| `provider` | Both workers were waiting. This one had provider capacity. |
| `capacity` | This worker passed the local resource checks. |
| `headroom` | The combined resource, quota and memory history score favored this worker. |
| `queue_depth`, `sessions`, `load` | A shorter queue, fewer occupied slots or lower reported load broke the tie. |
| `name` | The measured factors tied. Rally used the worker name. |

No eligible destination gives `null` for both fields. Always check `ready`
separately. A proposed worker can still be busy.

Each `workers` entry includes `availability` and an ordered, deduplicated
`reason_codes` list. A `ready` worker has an empty list. A `busy` worker
has a current capacity or workspace constraint. An `incompatible` worker
needs a change to the request, checkout, registration or configuration.
An `unknown` result means the evidence is missing, stale or unrecognized.
Use the codes for display logic. Older clients can still use `reasons`.

| Reason codes | What to check |
| --- | --- |
| `load`, `memory`, `session_limit`, `workspace_busy` | Wait for lower load, more spare RAM, a free local slot or the selected workspace. |
| `provider_limit` | Check provider capacity. The worker can have free local slots. |
| `memory_limit` | The request exceeds the configured memory ceiling. Check the budget or select a compatible worker. |
| `project_missing`, `project_ambiguous`, `project_unavailable` | Check the project, repository and branch on that worker. |
| `project_link` | A matching link lacks mount approval. Select the current project and repository. |
| `project_base` | The worker checkout has a different commit. Restore the approved base on an eligible worker. |
| `unsupported`, `capability`, `model`, `settings` | Check worker policy, available tools, the exact model and ordered modes. |
| `provider_unavailable`, `provider_unknown` | Check provider access and the freshness of its observations. |
| `offline`, `probe`, `unknown` | Recheck reachability and worker measurements before relying on the result. |
| `preparation`, `verification` | Watch the original task for a retry or confirmation. Keep the same order. |

Blocked queued and held tasks also report `reason_codes` in `status`
and `list`. The sender recognizes known messages from older workers.
New workers can include the same field in the initial receipt. A receipt
records acceptance, so use task status for later changes. Where supplied,
`retry_at` is the earliest retry time in Unix seconds. It cannot predict
when execution will start. Never calculate a start time from queue depth.

### Read the next step

Each preview worker, current task and new acceptance can include
`guidance`. The CLI and the admin dashboard use the same projection.
For example, a queued order targeting an old checkout link may return

```json
{
  "state": "queued",
  "reason_codes": ["project_link"],
  "guidance": {
    "version": 1, "state": "needs_action", "actor": "sender",
    "action": "check_project", "reason": "project_link",
    "next": "Check the current project and repository on the sending device."
  }
}
```

| Version 1 guidance state | Meaning |
| --- | --- |
| `ready` | Preview passed. The worker still checks the submitted order. |
| `waiting` | Rally will retry a queued task as capacity, workspace or preparation allows. |
| `checking` | Evidence is missing, expired or awaiting verification. |
| `needs_action` | The current desk owner or worker owner should inspect a setting, resource or held order. |
| `running`, `complete`, `failed`, `cancelled` | Current task outcome. Check `draining` separately for slots still held. |

`actor` is `rally`, `sender`, `worker_owner` or `none`. The optional
primary `reason` selects one of the codes above. Check all the codes for
independent blockers. Clients can localize `action` or show the plain
text in `next`. With an unknown version or missing fields, fall back to
the task state and known reason codes. Use the original task state,
verification and permissions for operations. Guidance never authorizes
dispatch, editing an order, a retry from the sender or terminal access.
Previewing alone does not schedule any retries.

When available, `blocked_since` and `checked_at` are the first and most
recent observations of the current blocker in Unix seconds. An unavailable
checkout is checked after 15 seconds, doubling to a maximum of five
minutes. Correcting that order makes it eligible for an immediate check.

### Read session activity

A task can stay `running` after it publishes a review or while it waits
for input. Check `activity.state` in `rally status`, `list`, `work` or
`job`. Version 1 reports these independent observations.

| Observation | Evidence |
| --- | --- |
| `waiting_for_input` | An unanswered question in the current verified coding revision |
| `result_ready` | A review or change set has been published for this attempt |
| `working` | Recent terminal activity or measured workload CPU use |
| `idle` | At least five minutes since the last signal |
| `possibly_stalled` | At least one hour since the last signal |
| `unknown` or absent | No reliable reading for this attempt, or no support on the worker |

For a question or result, `guidance.actor` is `sender` and the action
is `read_question` or `read_result`. Use the original `source` even if
the order now has another `owner`. Use `inspect_session` as a prompt
to check before acting. A redraw may produce activity and quiet work can
still make progress. No observation changes a task, frees a slot or
authorizes input, a retry or termination.

The worker reads terminal metadata for a verified attempt without
capturing terminal text. On Linux, at least 5% of one logical CPU over
at least five seconds in that attempt’s supervised group also counts.
For timed observations, `observed_at`, `last_activity_at` and `valid_until`
are Unix seconds. `quiet_seconds` describes the interval at observation.
Discard expired or cached readings. Probes expire within two minutes,
so a lost connection cannot turn into a stall warning.

### How memory history affects placement

Eligible Linux workers can include a `memory_history` summary for the same
work kind, heavy flag and requested MiB. Rally looks at the last 256 local
attempts within 30 days and requires at least five matching observations
with verified resource limits and exit counters. The summary counts
successful completions and out-of-memory events. Five successful samples
also yield a 90th-percentile peak in MiB. The sender ignores summaries
older than two minutes and summaries from expired probes.

After at least two out-of-memory events, the observed failure fraction
adds at most 0.25 to that worker's placement cost, including in batch
planning. The score never changes a worker limit, memory budget, model,
mode or pinned destination. Missing history has zero cost.

### Understand a provider wait

A worker can have a free session slot and no provider quota. Read the
selected worker's optional `provider_wait` alongside all its `reason_codes`.
A worker can report both load and quota pressure. Check project and model
errors first. Waiting for capacity cannot supply a missing checkout.

| Cause | What can help |
| --- | --- |
| `weekly_quota`, `quota` | Check the reported reset and confirm the next reading. |
| `slots`, `capped` | Wait for a slot or check the provider limit. No reset has been verified. |
| `checking`, `stale`, `login_changed` | Wait for a fresh observation of the active login. |
| `signed_out`, `missing`, `unverified` | Check the worker's sign-in, collector, roster and clock. |

When an allowance expires while other workers are answering, the sender
asks that worker once more for a live reading. It also checks once more if
the worker was still refreshing its active login. This repeats the placement
query without sending task text. The new reading replaces the entire prior
reply. An expired allowance cannot confirm a placement.

Times are Unix seconds. Only show `reset_at` while
`observed_at <= now < valid_until <= reset_at`. Each exhausted account must
clear all blocking windows. Among verified alternatives on the worker the
earliest such reset is an estimate. Hide it when evidence expires, including
on a screen left open. A separate `refresh_after` ends the receiver's short
cooldown on demand checks. A watcher can publish sooner. Neither time
schedules a retry or reserves a start. Older peers may omit all these fields.

Use [batch planning](resources.md#plan-parallel-work) to check whether
several individually ready requests can fit together. Workflow previews
check independent first steps together. A deferred step can report
`batch_capacity`. The receiver still checks every task on arrival.

## Correct a queued task

```sh
rally amend "$task_id" --repo sample
rally status "$task_id" --human
```

Run this from the current desk owner in the original project context. Correct
one task at a time with `--repo`, `--mib`, `--model`, `--provider`, `--effort`
or repeated `--requires` (replaces the requirement list). The worker records
the change and increments `revisions`. The original request, task ID, brief
and input are preserved. An existing worktree keeps its repository.
A reservation in progress, a launch claim or a saved session prevents
correction. Failed preparation with no launch claim can be corrected.
To recover a lost reply, repeat the identical correction with
`--key` and the printed amendment request ID. Check status to see the
current task settings. The original submission receipt stays unchanged.

If the project was renamed, first check the new name on the assigned worker.
An old compatibility link never authorizes writes. From the original
unconfined peer, correct a single standalone order before its first reservation.
An accepted correction can start the order as soon as it passes admission.

```sh
rally doctor --live --project new-name
rally amend "$task_id" --new-project new-name --repo current-repo
rally status "$task_id" --human
```

The worker checks the new checkout and recalculates the worktree path.
Omit `--repo` to keep the original repository selector. Group orders,
workflows, pinned snapshots, continuations, orders with handoff history
and existing worktrees keep their original project. A confined sender
cannot change project.

## Review a private packet with six agents

Set `harness`, `model` and `packet` to the requested adapter, exact model ID
and local input directory. This example requires an adapter and model that
support ultra effort, fast mode and saved sessions.

```sh
rally submit \
  --project sample --kind review --target node-a --agents 6 \
  --harness "$harness" --model "$model" --effort ultra --fast --persistent \
  --scope read-only --input "$packet" \
  --task "Independently review the supplied evidence and cite the files supporting each finding."
```

- `--agents` accepts 1 to 256. One transaction creates the group and a
  separate task for each agent, with its own workspace, session and result.
  Each task starts as slots, memory and provider capacity permit.
- For a Linux destination the input directory contains at most 2,048 regular files totaling 16 MiB.
  Avoid links. Rally checks recognized `sha256sum` entries in `READY`,
  `SHA256SUMS` and `SHA256SUMS.txt` and verifies the packet digest across
  transfer. The agent reads the staged copy in `RALLY_INPUT_DIR`.
- In `read-only` scope the project stays read-only. Rally asks each agent
  to write `review.md` (up to 16 KiB) and its SHA-256 digest in `READY`
  under `RALLY_RETURN_DIR`. [Collect each review](#save-a-review) on the
  original machine. The default `worktree` scope permits edits in the
  task's checkout.
- Omit `--harness` and `--model` to let Rally select a harness and its best
  known model. Effort defaults to the adapter's maximum. A busy pool cannot
  substitute a weaker model. `--persistent` means the session must be saved
  and resumable. It can be combined with `--effort ultra`. Speed is
  independent. Use `--fast` or `--no-fast` to require a specific setting.
  See [adapter details](../tools/dispatcher/README.md#execution-settings).
- Set `--mib` for a memory budget and repeat `--requires` for required
  capabilities. An unsupported setting or stale harness must surface in
  the receipt, task status or machine load. Check the reported blocker and
  fallback. Preserve the order while correcting the cause.

## Check your inbox

On the peer that submitted the order, run the following in the same
project context. The inbox queries workers directly. Opening it never
retries delivery, attaches a terminal, reads a review into the response
or marks anything as read.

```sh
rally inbox --human
rally inbox --active --human
rally inbox --project sample --target node-a --human
```

The first command includes finished work. `--active` limits the view to
sessions still running. Use a row’s next command to open a published
review, inspect the latest coding changes or read a question. After a
handoff, only the original sender can do this. For captured changes,
keep that sender's private acceptance record. If the command includes
`--revision`, use the same value with `rally answer` and pass the answer
with `--answer-stdin`. An answered question disappears from the index.
A new revision supersedes the previous one there.

After reviewing a failed or successful task, acknowledge it once on the
original sender. Use the task ID shown in the row’s next command.

```sh
rally inbox --ack "$task_id"
rally inbox --archived --human
rally inbox --archived --project sample --target node-a --human
```

The sender checks that the worker confirms the task has exited, then
saves a small marker in its private mailbox. Repeating the command is
safe. Only that attempt leaves the default view. Active and held work
stays visible. The archive uses the same filters and paging as the
inbox and still needs the worker online. `rally status`, `rally list --all`
and result access are unchanged.

JSON version 1 returns `items`, `sender`, `unavailable`, `before` and
`ready`. An item includes its worker, task ID, original job ID, project,
generation, state, creation time and topic. No prompt, answer, review,
diff or resume identifier is included. A page puts questions and results
first, followed by suspected stalls, held, failed and completed work.
Use `--before "$before"` with the same options until the cursor is null,
even on a page with no items. A cursor is a position in each worker's
history, independent of inbox access. Start again at the first page to
see newer changes.

Exit 1 or a nonempty `unavailable` means the view may be incomplete.
Retry that page when missing workers return. Older receivers may need
an upgrade. Check the order on its sender with `rally job` if the
worker has yet to confirm delivery.

## Follow one job from the sender

The request ID printed before delivery is the permanent job ID.
`submit` also returns it as `job_id`. A job can have multiple tasks and
each task can have several attempts. From the original device and project
context, use the same ID to follow all members, including after a move.

```sh
rally job "$request_id" --human
rally job "$request_id" --follow --timeout 600 --human
rally job "$request_id" --member 2 --output second-review.md
```

The first two calls only observe. The last creates a new private file after
verifying the published review. Omit `--member` for a single review.
A single lookup can save a ready review before the session ends.
`--follow` still waits for every member to finish.
For a coding order with change capture, `rally job "$request_id" --changes`
returns private JSON for the current revision of the verified attempt,
including an outstanding question or a frozen change set. Plain status omits the returned content.

Job JSON version 1 includes `delivery`. An `accepted` job reports
`history`, `destination`, the ordered `ids`, confirmed `tasks` and a list
of `unavailable` task IDs. Read `tasks[].guidance` for the next step.
`pending`, `transferring`, `changing` and `withdrawing` leave delivery
unconfirmed. `withdrawn` shows the IDs cancelled or draining at withdrawal.
`rejected` reports a saved refusal. Only a complete, confirmed route can
lead to a status or result read. If any reply is missing, repeat the
lookup. Use `receipt` to actively recover a pending delivery or transfer.

A single read exits 0 for a complete observation, 2 for a pending or
partial view, or 1 on error. With `--follow`, Rally checks every two
seconds by default and exits 0 when all tasks succeed, 1 on an unsuccessful
outcome, 124 on timeout or 130 on interruption. The timeout covers status
checks. An optional result read follows completion. No lookup resubmits,
moves, cancels or changes a job. From a different peer, continue to use
`rally status TASK_ID` for shared task metadata.

## Receipts and retries

The client prints a request ID before delivery. An accepted response includes
`id` for the first task and `ids` for the full group. Record them all.
Acceptance means the destination committed the tasks. A reservation can
exist before the harness is verified. The `phase` field distinguishes a
starting process, pending verification and verified execution.

```sh
rally receipt "$request_id"
rally status "$task_id"
```

Use `receipt` on the original machine in the same project context to resolve
an interrupted reply. It reads the saved receipt or retries the saved
order at the original destination. If automatic placement failed before
a route was chosen, `receipt` tries placement again. The client retries a
pending delivery once. An initiator-only peer can recover with `receipt`
from the CLI. Use the original project context for confined work.

For automatic orders with a specified or inferred project, the sender's
`rally serve` checks for a ready alternative while the original worker is
blocked. A CLI-only sender can do the same with `receipt`. A move keeps all
task IDs and settings together. It requires new receivers at both ends and
proof of release from the previous worker. A missing response never proves
release. During a transfer, check the original receipt if status is between
owners. The old and new workers must be able to communicate.

A named target, a shared work ID, an offer to hand off management, an
existing worktree, a correction or a reservation of any group member
keeps the group on its worker. Orders accepted by older releases
also stay on their worker. An automatic order never revisits a prior owner.
Use `status` for the current worker and `moved_from` for the previous one.

If preparation repeatedly fails, the worker retries after 15 seconds
and doubles the delay up to 15 minutes. See the blocker and `retry_at`
in the task details. The `status` reply includes the total `attempt_count`
and the 50 most recent attempts.

Rally rejects an unknown destination or an impossible adapter combination
immediately. A known worker that is offline can still receive the original
order when it returns. Orders have no automatic expiry. Withdraw obsolete
work with `cancel` before it starts.

A pending response exits 2. Validation and delivery errors exit 1. Adjust the per-peer
timeout with `--wait SECONDS` before the command.

For programmatic delivery, choose a unique 32-character lowercase hex
`--key` before submitting and reuse it only with identical arguments from
the same source. The destination stores its decision with the source and
key. A new key creates new work. Never send an uncertain order to a second
machine or use a new key to check the first.

### Follow an order across multiple workers

If a client goes offline while an automatic order moves, recover the full
route on the original sender, in the original project context.

```sh
rally receipt "$request_id" --history
rally status "$task_id"
```

Like an ordinary receipt lookup, the first command can retry delivery or
advance a blocked order. On acceptance it adds a `history` object to the
usual JSON. For example, a task that started in the queue on `node-a`
and moved twice has this history.

```json
{
  "version": 1,
  "request": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "ids": ["bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"],
  "initial": "node-a",
  "moves": [
    {"from": "node-a", "to": "node-b", "confirmed": true},
    {"from": "node-b", "to": "node-c", "confirmed": true}
  ]
}
```

The sender checks its saved destination, release and acceptance records at
each move. The ordered task IDs stay the same. A pinned or unmoved order
has an empty `moves` list. A proposed worker is never a confirmed move.
The history leaves out device IDs, private input and local paths.

For a client that stores a destination between polls, use these checks.

1. Match the original request ID and complete ordered `ids` in the receipt
   and history. Follow confirmed moves in order from `initial`. Require the
   last known worker on that path and no repeats. The end must match both
   `target` and `destination`. Reject any change to an explicit pin.
2. A pending reply (exit 2) may name a proposed target and include the
   original task IDs. Keep the prior binding and retry the same receipt.
   Pending, refused and withdrawn replies carry no history. If the records
   disagree or a sender lacks this option, do not infer a move from status
   alone. Never submit a second order to resolve an uncertain transfer.
3. Check fresh task status against the confirmed worker, source, project,
   task ID and requested settings. If a move raced the read, reconcile
   again. Status has its own read ID. The receipt proves acceptance only.
   Require verified execution before using a [returned review](#save-a-review).

## Wait for a task

Use one committed task ID from `ids`. Each member of a group has its own
outcome. Anyone on the roster can follow it.

```sh
rally wait "$task_id" --human
rally wait "$task_id" --timeout 600 --interval 5
```

Rally asks the workers for status, then follows the worker that confirmed
the task. It keeps checking through temporary outages. The default timeout
is 300 seconds including peer lookups, with a two-second pause between
checks. Both durations accept positive fractional seconds. The global
`--wait` sets a separate per-peer timeout.

| Exit | Meaning |
| --- | --- |
| 0 | The worker recorded success. Check `task.draining` to see if it still holds capacity. |
| 1 | The task failed, was cancelled or is held. Also used for errors such as a task ID that every worker rejected. |
| 124 | The wait timed out. Check `unavailable` and any `last_known` status. |
| 130 | You interrupted the wait. |

Waiting only reads status. You can repeat it with the same ID after a
timeout or interruption. Running tasks continue independently. If delivery
is still pending and you only have a request ID, use `rally receipt`.
A legacy roster without `workers` asks every member for status. If a
member never responds, an unknown task ID can time out with 124.
List the receivers explicitly to avoid polling initiator-only peers.

## Save a review

On the machine and in the project context that placed a read-only order,
set `private_dir` to an existing private directory and choose a new file.

```sh
rally result "$task_id" --output "${private_dir:?}/$task_id.md"
```

Rally checks the task ID, decodes the content and verifies its 16 KiB
limit and SHA-256 digest. It creates a private file (mode `0600`) and
prints a JSON summary with the task ID, path, byte count and digest.
An existing file or symbolic link is left untouched. Choose another name
to save a second copy. Omit `--output` to receive the original JSON with
the digest and base64-encoded content. Treat that reply as private.

## Cancel a task or withdraw an order

Run `cancel TASK_ID` from the current desk owner in the original project
context. It names one member of a swarm. On the original sender, the
request key names the whole order, including members accepted before
a reply was lost. After an accepted [handoff](orchestration.md#hand-off-management),
only task cancellation by the current owner is available. A second desk's
retry key cannot withdraw an accepted group.

```sh
rally cancel "$task_id"
rally cancel --request "$request_id"
```

Cancellation fences queued work, retries and result acceptance. **Live
sessions keep running.** A launch already in progress can still enter
its session. Rally keeps counting that reservation and reports
`draining: true` until it observes exit. Check `status` for the current
state. On updated workers, `rally load --human` shows how many reserved
slots are **draining** and how many are waiting after cancellation or
completion. The JSON fields `draining` and `cancelled_draining` are
subsets of `active` on a machine and `reserved` on a provider pool.
Do not add these counts to occupied sessions. A cancelled task with no
attempt holds no slot. A missing probe cannot free a reservation.

On Linux, the worker owner can [preview a graceful exit](fleet-checks.md#cancelled-pi-reviews)
for a detached read-only Pi review. Cancellation alone never requests an exit.

Completed and held tasks, saved receipts and evidence are retained.
An unknown cancellation outcome can be checked with `status` and safely
retried with the same task ID.

To stop delivery while waiting for a task ID, use `cancel --request`.
The sender records withdrawal before contacting any worker. A request
with no chosen destination stops locally. After a confirmed release the
sender follows the saved transfer and withdraws at the new destination.
For a pinned route, the original worker must record the withdrawal. Until then work
already sent might still start. On exit code 2 use
`rally receipt "$request_id"` to repeat withdrawal. The local
outbox service also retries interactive withdrawals. Neither retry
resubmits the original order. A successful response lists task IDs,
cancelled IDs and any still draining when the worker confirmed.

## Fleet visibility

`rally load --human` separates activity from the host gate. An idle
worker can already be at its load limit. A busy worker can have spare
capacity. JSON `host_gate.state` is `open`, `blocked`, `checking` or
`initiator-only`. The host checks load, occupied sessions and enough free
memory for the smallest supported task. Use `preflight` for the actual
budget, provider, project and settings. An open host gate alone never
guarantees execution.

For a quick summary, append `--human` to `load`, `list`, `status` or `wait`.
The default JSON contains the complete reply. With `--human`, `wait` also
prints changes in phase, blockers or connectivity to standard error.

| Command | What to check |
| --- | --- |
| `rally load` | Worker state, occupied and total slots, queue depth, load, available memory, pools, harness versions and blockers |
| `rally list` | Active and draining tasks across machines |
| `rally list --all` | Include finished tasks in a bounded batch from each destination |
| `rally list --all --before "$cursor"` | Continue from the previous batch's `before` value with the same filters |
| `rally list --workflow sample-review --orchestrator reviewer` | Active tasks matching both labels exactly. Use either filter alone or add `--all` for history. |
| `rally dashboard` | [Fleet dashboard](dashboard.md) on private HTTPS with optional task terminals. Use `--local` for metadata only |
| `rally dashboard --allow-submit` | Let the dashboard host’s Tailscale owner [preview and send a task](dashboard.md#send-a-task-from-the-dashboard) from a browser |
| `rally status "$task_id"` | Origin, destination, session, attempts, requested settings, verification evidence and blockers |
| `rally wait "$task_id"` | [Wait for an outcome](#wait-for-a-task) and return the final status |

The active list includes all pages. History reads up to 100 tasks per
worker per request, sorted within each batch. Each worker has its own
position in the returned cursor. Keep the same roster and filters and
continue until `before` is null, even when a filtered batch is empty.
Check `unavailable` on each batch. On a partial read, keep the original
cursor to retry that batch. A task ID also works directly with `status`.

In the dashboard, **All** reads the first history batch. **Load older**
extends the searchable list. The timer updates live work only. Use
**Refresh history** to reload recent completions. Paste a full task ID
in search and choose **Look up this task ID** to inspect older work
directly. For an eligible Linux or macOS task, open the drawer to access its
[interactive terminal](dashboard.md#interact-with-a-running-task).

Any peer can query the same workers. An explicit `workers` list keeps
initiator-only members out of worker discovery. For compatibility, a
roster without that list queries all members. Check `unavailable` for
incomplete coverage. An unreachable machine may still be running tasks.
`load` labels it `offline` and, when available, shows its timestamped
`last_known` sample separately. This cached observation never supplies
live placement capacity.
Use `verification` for observed evidence. Requested fields alone do not
establish that a harness started or that a session was saved. Shared views
exclude prompts, packet contents, private return files and transcripts.

## Resume a saved session

The original source and project context can retrieve the private `resume`
fields with `status` once the session is verified. Preserve the target,
worktree, branch and `resume_id`. After the previous attempt exits, use
those fields and the original settings to order a single follow-up.

```sh
rally submit --project sample --task "Recheck the disputed finding." \
  --target "$target" --worktree "$worktree" --branch "$branch" \
  --harness "$harness" --model "$model" --resume-id "$resume_id" \
  --effort ultra --fast --persistent --scope read-only --input "$packet"
```

Resume on the original worker. Preserve the original result and keep the
follow-up task ID separately. A saved conversation does not transfer a
running process or authorize a duplicate launch.

## Operational reports

This optional external desk automation is independent of Rally orders
and visibility. When the collector is configured for your machine,
write a private UTF-8 file up to 256 KiB at
`~/projects/rally/reports/<id>.md` outside checkouts. Use a fresh
ID and include the machine, time, problem, non-secret evidence and any
related task IDs. Send work separately through `submit`.

The desk's outbound automation collects reports from each configured
node, registers each finding in SQLite and returns `<id>.ack`. Check
`status` for `registered`, plus the ID, source, registration time and
digest. This confirms receipt of the report. Follow any task separately
by its task ID. Keep the report pending until acknowledged.

The desk command `python3 -I tools/dispatch.py --config dispatcher.json reports`
lists source, ID, digest and creation, registration and delivery times.
A registered finding with no delivery time still needs acknowledgement.

When the desk is unavailable, reports stay on their source machines.
The collector flags reports overdue by more than two minutes, unconfirmed
deliveries and invalid records. Check `report_alerts` in the desk's private
`requests.json` and service logs, including after recovery from an outage.
Preserve the original report for retries. A changed report or conflicting
acknowledgement requires investigation.
