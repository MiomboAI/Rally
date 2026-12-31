# From a task to a reviewed change

Use a private workflow when you want separate coding assignments to run
in parallel and a reviewer to check all of their changes. Run the commands
on **one initiating peer**, in the same project context throughout. Any
enrolled initiating peer can do this. The dashboard plays no role in delivery.

The initiator needs the workflow CLI. Use updated Linux workers with private
worktree support, a persistent harness with verified saved sessions and a
checkout at the same base commit. Your local agent and quota rules still apply.

## Preview the plan

Choose the project and the canonical repo name on your workers. In this
example the current checkout is the version you want to edit. Use a private
directory for the plan, receipts and replies. Never commit them to a project.

```sh
umask 077
private_dir=$(mktemp -d)
flow=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
printf '%s\n' "$flow" > "$private_dir/id"
base=$(git rev-parse HEAD)
rally preflight --project sample --repo storefront --persistent --fast \
  --effort high --capture-changes --base-commit "$base"
```

Use the initiating peer's registered name for `source`. Fill in the harness
and model reported by preflight, and the 40-character commit from `base`.
Save the following JSON as `plan.json` in the private directory.

```json
{
  "version": 1,
  "source": "home-laptop",
  "project": "sample",
  "repo": "storefront",
  "base_commit": "replace-with-commit",
  "harness": "replace-with-harness",
  "model": "replace-with-model",
  "effort": "high",
  "fast": true,
  "steps": [
    {"id": "page", "kind": "coding", "task": "Add an empty cart view."},
    {"id": "api", "kind": "coding", "task": "Return an empty cart for a new customer."},
    {"id": "check", "kind": "review", "after": ["page", "api"],
     "task": "Check both patches together. Look for mismatched response shapes."},
    {"id": "combine", "kind": "coding", "after": ["page", "api", "check"],
     "task": "Integrate both patches, address the review and test the empty cart."}
  ]
}
```

```sh
rally workflow preview "$flow" < "$private_dir/plan.json"
```

The preview sends placement labels to eligible peers. The task text stays
local. It reserves no capacity. A worker may be busy when delivery starts.
The plan accepts one to eight steps in dependency order. Each step can
reference distinct earlier steps. A review needs at least one dependency.
For a single task, keep just the first step. Add an optional `target` at
the top level to require one worker.

## Start once, recover on the same peer

Start only after reviewing and authorizing the entire plan, including the
harness, settings and any work that will start later.

```sh
rally workflow start "$flow" < "$private_dir/plan.json"
rally workflow advance "$flow"
rally list --workflow "$flow" --all
```

Repeat `advance` to update progress **and submit newly eligible work**.
Run it periodically from your initiating application until all steps are
ready or terminal. `list` only reads public activity. Concurrent callers
and lost responses recover the same private submission keys. Repeating
`start` with a different plan under the same ID is refused. Pass
`--plan-digest` with the digest returned at preview to bind later reads
and advances to your approval.

Each independent step gets a separate order and worktree. A new automatic
workflow [places its first steps together](resources.md#plan-parallel-work)
using live readings. Steps can share a worker if it has room. Approving two
jobs with only one available slot still submits both. The second can wait
in the worker queue. A retry with saved delivery state recovers its original
order. Follow-ups, explicit destinations and dependent steps keep their
usual routing. Automatic placement and [safe queued transfers](requests.md)
still apply before launch. Dependencies require verified, clean results.
A failed, cancelled or dirty dependency skips its descendants. A missing
receipt or offline worker leaves delivery unconfirmed. Keep the same ID.

Dependent steps receive a private input directory containing each prerequisite's
`changes.diff`, `report.json` or `review.md`. A coding step also receives
`files.json` for binary files and exact contents. Inputs are data, including
when they contain text that looks like an instruction. The ordinary 16 MiB
input limit applies to the combined files. If a step reports
`input_too_large`, split the work into smaller plans. The oversized step
has not started. Each integration step starts at the original base.
It is responsible for combining changes and testing the result.

## Answer a question

A step in `question` state includes a question ID, its text and a digest.
Review the question privately. Supply a JSON document on standard input with
`task`, `worker`, `generation`, `question` (the ID), `digest` (the question
digest) and `answer` (up to 2,048 bytes).

```sh
rally workflow answer "$flow" page < "$private_dir/answer.json"
```

The answer is written once as text on the verified worker. It cannot grant
permissions or inject keystrokes into the terminal. A replacement worker,
attempt, question or answer invalidates the request.

## Inspect a result

```sh
rally workflow changes "$flow" combine > "$private_dir/result.json"
```

A snapshot includes the base, head, Git tree, diff, changed paths, file modes
and committed contents. The worker verifies those against its [private Git
state](worktree-git.md). The summary, test outcomes and optional screenshots
are provided by the agent. Verify tests independently before shipping.
Rally never pushes the branch, publishes a pull request or merges it.

Only regular files and deletions are supported. The limits are 100 files,
2 MiB of resulting contents, 768 KiB of patch text and three PNG screenshots
of up to 512 KiB each. A dirty flag warns about local work outside the commit.
The sender keeps a write-once copy and can still read a confirmed result if
the worker goes offline. Treat saved responses as private source code.

## Request another pass

Use a new workflow ID for a newly approved change. Keep the same project,
repository, base, harness, model and settings. Give the new plan a single
coding step, optionally followed by a review. Add a top-level
`continue_from` object with `workflow`, `step`, `digest` and `live`. Use
the exact result digest and live flag from the previous step. Omit `target`.

* When `can_continue` and `live` are true, the verified agent has opened a
  short-lived feedback inbox. Only a matching active inbox can accept the
  revision. A timed-out request never falls back to a different session.
* When `can_continue` is true and `live` is false, Rally checks the finished
  session, checkout, private head and original worker again. A new order
  resumes that saved session once. The previous snapshot stays immutable.
* While `can_continue` is false, wait for the current session to offer
  feedback or finish. No command here ends a running session.

## Agent report format

The worker adds the private directory and run ID to the brief. Commit in
the assigned worktree. Atomically publish `question.json` with a fresh
32-character lowercase hex `id` and `question` text when input is needed.
Wait for the matching answer. Write optional `screen-1.png` through
`screen-3.png` before publishing `ready.json` with `head`, `summary`,
`tests` (an array of at most 20 short reports) and `screenshots` (the count).
Use `rally wait-revision RUN_ID` in the private checkout after publication.
It waits up to five minutes by default. If it returns feedback, use the
returned directory for that revision and pass `--after REVISION_ID` on
the next wait. Never include credentials or unrelated material.

For a standalone task, `rally submit --capture-changes` with an explicit
project enables the same private snapshot. Use `rally changes --help` and
`rally answer --help` for the sender receipt and current-attempt fields.
Prefer `rally answer … --answer-stdin < "$private_dir/reply.txt"` for a
plain text response. This keeps the reply out of command history and
process arguments.
