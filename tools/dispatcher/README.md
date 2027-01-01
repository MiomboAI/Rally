# Rally operator guide

All peers can issue orders and see fleet activity. Only workers receive
orders and execute tasks. An initiator-only peer uses the CLI and
[private roster](../../docs/peers.md). It needs no receiving service.
Rally has no coordinator role.

```sh
tools/rally load
tools/rally submit --project sample --target node-a --task "Review the change" --scope read-only
tools/rally list
tools/rally status "$task_id"
```

See [orders and results](../../docs/requests.md) for swarms, verified
settings, saved sessions and receipt recovery. Every member has the
same authority to initiate work.

## Workers

Use `members` for the full roster and `workers` for the execution hosts.
Omitting `workers` preserves discovery across all members. Each worker
runs `tools/rally serve` with its local meter, pinned launcher, SQLite
store and observer. Use Python 3.11+ and Git. Linux execution needs tmux,
Landlock ABI 3+, cgroup v2 and a user manager supporting the
[scope properties](../../templates/rally-lane.scope.in) and
`systemd-run --expand-environment=no`. See [local exercises](../../README.md).

## Execution settings

Specify a task and project. Omit `--target` to use automatic placement.
Set `--harness`, `--model` and `--effort` for exact requirements. Otherwise
Rally prefers the default harness when available and selects the best
known model and maximum effort. For ambiguous model families supply the
provider's `best_models` mapping by harness. Quota exhaustion cannot
change the pinned model.

| Adapter | Default effort | Execution details |
| --- | --- | --- |
| `codex` | `ultra` | Runs interactively with `--no-daemon`. Honors explicit fast tier and checks installed model capabilities. |
| `claude-code` | `max` | Preferred harness, executable `claude`. Uses `--permission-mode acceptEdits`. |
| `pi` | `max` | Requires a matching metered provider. No fast mode. |

For a Codex review use `--effort ultra --fast --persistent`. This means
ultra reasoning, fast service tier, and a saved session that can be resumed.
Saved-session verification currently requires Codex on Linux. The last
flag is independent of the effort setting. A direct order supplies
the `owner_order` and `ultra_authorization` audit fields. No separate
permission step is required. Check `verification` in the task status for the
execution settings, harness version, scope and resumability. A saved thread
must match the worktree, model and effort. Rally checks the CLI fast-mode
readback and the executed arguments. Launcher evidence cannot measure a
provider's internal processing speed.

Rally compares the installed harness with the current stable release and
any configured version floor. A private `release_cache` can supply a current
`observed_at` epoch and `versions` map. Supported Linux installations are
updated through the owning package manager or native updater and probed
again. An unknown release or unsupported updater can leave work queued
pending a safe update. On macOS use the harness's normal updater. Check
machine load and task status.

## Provider evidence

For a single dedicated Codex login, see the [reference collector](../../docs/collector.md).
The following contract covers external meters, including shared pools.
Include `windows` even when the provider reports no windows (`[]`).
Set `node.ttl` for admission and the top-level `provider_ttl` for model
discovery (default 90 seconds). With separate files, quota stays valid for
at most `node.ttl` seconds. Login and model evidence expires at the
shorter of the two lifetimes. Verification and admission use the same
deadlines. Check the account on both sources. Refreshing one file never
renews the other. Preserve each pool's original `observed_at` when
rewriting a file with observations from different times.

For example, a quota observed at 10:00 with a one-hour lifetime and a
login verified at 10:42 with a five-minute lifetime permit a decision
only until 10:47. A credential expiry or a quota reset can shorten that
interval. A confirmed zero stays blocked, and an expired reading
requires a new observation.

[The example cache](../../templates/dispatcher.example-cache.json) has
deliberately expired synthetic times. The private collector atomically
publishes a JSON object with `observed_at` and a `pools` map. Use Unix
seconds or ISO timestamps with time zone. A pool and every nonempty
quota window must have `status` equal to `ok`. Each window needs
`0 < pct_remaining <= 100` and a future `resets_at`. Expired windows
block work pending a new observation. Repeated account identifiers or
identical window readings under different pool IDs can indicate a meter problem.
Investigate the collector's identity binding.
If multiple machines share one quota, assign them one pool ID.

Each pool also needs live `auth_verified` and `model_verified` booleans
both true, `harness`, exact `model` and a positive integer `slots` ceiling
for the account. Partition shared capacity across execution hosts and
keep all local meter observations current.
Use the optional separate `provider_cache` with its own `observed_at` and
`pools` map for these fields when the quota cache lacks them. All clocks,
including any per-pool timestamps, must be current. An observation must
come from the authenticated provider for the declared pool. Never populate
verification from an executable probe, a requested model or quota alone.

For a confirmed sign-out, publish a fresh observation from the worker's
execution environment. This example shows a synthetic entry in `pools`.

```json
{"pool-a":{"harness":"codex","auth_verified":false,"auth_state":"signed_out","model_verified":false,"status":"unavailable","windows":[]}}
```

Use the actual observation time in the enclosing `observed_at`. The same
negative login observation can go in a separate `provider_cache` alongside
a current quota reading. A missing or stale observation cannot establish
sign-out. Never infer runtime login from the interactive desktop account.
Rally withholds capacity and omits unverified models from automatic selection.

## Optional external automation desk

The rest of this guide applies only to the legacy desk add-ons. A separate
host can run scheduled submissions, report collection, watchdogs, desktop
operations and proof exercises. When it submits work, it acts as an ordinary
Rally peer. Its settings and availability have no bearing on peer authority.

Keep this desk in `~/workspace/rally`. Its service checks the
absolute path, state location and operating system node name.

### Private configuration

Adapt [the example](../../templates/dispatcher.example.json) into the
untracked `dispatcher.json` on the desk. Its fictional helper paths and
authorization cannot run a lane. Set a private umask of 077. Keep helper
credentials local to their existing authority. Use absolute paths and
argument vectors without shell wrappers or secret values. Require all
worker identifiers to be distinct from the desk and from one another.

| Desk field | Meaning |
| --- | --- |
| `desk_root`, `desk_name`, `state` | Absolute desk directory, exact system node name and private local state beneath the desk |
| `lane_record` | Command vector for the existing private recorder, including its script path before the launch verb |
| `pool_cache`, `provider_cache` | Required local quota file and optional independent provider observations |
| `nodes` | Registry for automation routes, report collection and probes |
| `rally_config` | Optional private peer configuration path for scheduled orders. Defaults to the automation account's local Rally configuration. |
| `interval` | Positive seconds between cycles, default 15 |
| `registrations` | Optional trusted desk session identities keyed by the incarnation digest. Each registration can set `review_days` for [review only](../../skills/bundled/session-grooming.md). |

For each node provide `role`, `os`, `light_only`, `deny` (excluded work
kinds), `slots`, `reserve_mib`, `max_mib`, `max_load` (one-minute load),
`ttl` (probe and meter age limit in seconds), `pool`, `worker`, `helper`
and [capabilities and registration declarations](../../docs/sync.md).
Declare additional native home names and verified volume links in the
node’s [filesystem policy](../../docs/filesystem.md).
Use `worker_name` for the exact machine identity if different from the key.
The [report collector](../../docs/requests.md#operational-reports)
polls all nodes in the desk configuration and returns structured acknowledgements.
The separate [peer roster](../../docs/peers.md) identifies machines for
direct orders and queries.
Any enrolled macOS peer can submit requests. In the optional desk
inventory, use the `probe` role until the login meets the
[native worker requirements](../../docs/native-macos.md). An enrolled
worker uses its configured `slots` and `light_only` limits. Ordinary
worktree orders get a fresh checkout and a private tmux server.
The desktop maintenance interface excludes destructive operations.

Set the worker's `launcher` to the verified, absolute, versioned `rally-run`
outside all project workspaces. Linux preparation seeds folder trust.
On macOS use the standard harness login and follow the
[workspace instructions](../../docs/native-macos.md#workspaces) for
any trust settings needed in the per-task runtime home.

### Desk record and helper contracts

These routes support desk automation and proof exercises. Direct Rally
orders use the same recorder guard and permit checks locally on the
destination. They do not contact the desk recorder.

Use absolute paths for helper arguments and the recorder configuration.
Transport and recorder processes receive a private scratch working
directory per call. Their own file transfers must specify the destination.
See [helper output rules](../../docs/filesystem.md#diagnose-drift).

1. The worker query `helper` accepts a final shell line and forwards
   standard input and output. For `protocol` equal to `run`, the helper
   receives a framed RUN line followed by EXIT and returns RC, STDOUT
   and __END__ markers. A replayable real task on this protocol needs
   a separate binary-safe `stream_helper` for restores.
2. Put the [record guard](../record_guard.py) at the start of the private
   recorder's launch handler. Pass the original argument vector unchanged.
   The following integration assumes the guard lives in the desk checkout.
   Use the exact dispatcher policy path, including during candidate review.

   ```python
   import subprocess
   import sys
   from pathlib import Path

   desk = Path.home() / "workspace/rally"
   if sys.argv[1:2] == ["launch"]:
       subprocess.run([sys.executable, "-I", str(desk / "tools/record_guard.py"),
                       "--config", str(desk / "dispatcher.json"), *sys.argv[1:]], check=True)
   ```

   Keep a single launch entry and reject alternate or abbreviated verbs.
   Require a successful guard before writing the sidecar and dispatching.
   The dispatcher synthesizes all fields of the compatibility request.
   The guard consumes its exact projection once and asks the worker to
   prepare the matching, expiring admission. It creates no session.
3. The recorder writes attribution before invoking the configured
   `launch_helper` vector plus the single approved launch line. Require
   this helper to reject launches without matching records. Restrict
   worker permit preparation to the trusted recorder. Disable general
   producers at the transport policy boundary. See [trust assumptions](../../docs/architecture.md).
   Expiry, a mismatched checkout or an absent permit prevents launch.
   The dispatcher verifies the target checkout branch on the worker before
   claiming the launch, so a branch mismatch fails as preparation with the
   expected and actual branch named, instead of spending the one-use
   projection inside `permit.consume`. Launch helper stderr is captured
   into the task error. A claimed launch with no entered receipt and no
   session after the admission grace finishes as a `launch` failure.
   A cancelled attempt in that state retires and releases capacity.

### Desk operations

Keep recurring work in [JSON orders](../../automations/dispatcher/README.md).
For native resume, use a single task and identify the original target,
worktree, branch, harness, model and session. Direct orders do not enable
cross-machine replay. See the [recovery rules](../../SPEC.md) for proof
exercises with declared snapshots.

Desk configuration changes take effect at a cycle boundary. Check
`config_reloaded_at` and `config_reload_error` in `latest.json` after edits.
Follow the [rollout procedure](../../docs/rollout.md) for code changes.
A capped or exhausted pool appears under `unavailable` in `conformance`.
Stale or unverified observations need attention.

From the desk checkout run these commands as appropriate.

```sh
dispatch() { python3 -I tools/dispatch.py --config dispatcher.json "$@"; }
dispatch inspect
dispatch probe
dispatch start
dispatch service-status
dispatch conformance
dispatch hygiene --summary
dispatch reports
dispatch queue
dispatch history
```

For a desk-owned task, use `dispatch status ID` to inspect the task,
compatibility projection, effects and attempts. Use `dispatch why ID` for admission decisions.
`dispatch cancel ID` fences future completions without signalling a
session. A missing reply keeps the reservation. Use the worker's private
`~/.local/state/rally-lanes/<run>/status.json` and the desk records to
reconcile an uncertain outcome. Review `latest.json`, `hygiene.json`
and `dispatch repairs` in the private state. The `once` command takes
the same lock as the service and can dispatch pending desk tasks.
The idle automation cycle probes the fleet. Each Rally destination owns
its regular harness updates and registration repairs.

### Desk proofs

- `dispatch proof node-a node-b` runs a fixed synthetic counter on two
  distinct eligible Linux machines. It checks the off-host checkpoint,
  worker loss, recovery to 42 and rejection of late and duplicate results.
  Only the first fresh counter scope can be signalled.
- `dispatch restart-proof` crashes an isolated dispatcher. The production
  recovery trigger is configured [separately](../../docs/supervision.md).
- `dispatch real-proof --project sample --target node-a` requires a
  running desk service and a disposable project with a canonical checkout.
  The proof chooses its harness and model from that target's declared
  pools. Other workers' models cannot change this exercise.
  Worker preparation seeds folder trust. The exercise can consume quota.
  The fixed task asks the CLI to write the sum of 19 and 23 into a new
  run-specific file. The proof checks the recorder, confinement, kernel
  limits and one accepted answer, then attempts a duplicate. It never
  closes the session. Capacity stays reserved until observed exit.
  After five minutes an unplaced task is cancelled. Inspect the printed
  task ID and use `dispatch real-proof --task ID` to verify an existing
  result without another send.

Keep private evidence for each gate. See [rollout](../../docs/rollout.md),
[conformance](../../docs/conformance.md) and [migration](../../docs/migration.md).
