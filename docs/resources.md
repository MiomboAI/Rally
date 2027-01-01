# Worker memory and placement

Each Rally task has its own memory budget. Use `--mib` for a known limit,
including when submitting multiple agents. This order asks for two agents,
each with 8192 MiB.

```sh
rally submit --project sample --kind build --agents 2 --mib 8192 \
  --task "Build the project and report any compiler errors."
```

The worker records the selected `mib` in the receipt and each task. Check
`rally status TASK_ID` for that budget and any reason the task is waiting.
Use `rally load` to see worker capacity. An automatic order waiting for a
compatible worker stays in the sender's private outbox. The command exits
with code 2 and prints a request ID and the reasons for each exclusion.
The order appears in `rally list` with task IDs once a worker accepts it.
Use `rally receipt REQUEST_ID` on the sender to retry the original order.
An active `rally serve` on the sender also retries its account's outbox.

## Set defaults on a worker

Add the following top-level fields to the worker's private
[configuration](peers.md#configure-execution-on-a-worker) alongside `node`.
Choose sizes for your own workloads and hardware. These example rules are
optional and apply to new orders.

```json
{
  "default_mib": 2048,
  "memory_mib": {
    "projects": {"sample": 4096},
    "kinds": {"build": 8192},
    "capabilities": {"compiler": 12288},
    "heavy": 16384
  }
}
```

* An explicit `--mib` wins, even when smaller than a default. Use an integer
  between 64 and 1048576 MiB.
* Otherwise Rally uses the largest matching value across `default_mib`
  (1024 if omitted), the project, `--kind` (default `coding`), each
  `--requires` capability and `--heavy` if specified. Policy keys match
  exact names. A required capability also needs to be present on the worker.
* Set a larger value for projects with higher measured peaks. Use
  `memory_mib.projects` for repositories where every task needs the larger
  budget. Rally never infers requirements from prompt text.

With the example defaults a build of `sample` gets 8192 MiB. Adding
`--requires compiler` raises it to 12288 MiB. Adding `--heavy` raises it to
16384 MiB and requires a worker with `node.light_only` set to `false`.

After editing a worker configuration, run `rally doctor` to check the file.
The running receiver reads its settings at startup. Follow the
[receiver restart procedure](peers.md#run-the-worker-receiver) to apply
changes safely. Compare `receiver_revision` and `launcher_revision` in
`rally load` when upgrading. Existing orders retain their recorded budgets.

## Set a minimum on an initiator

If your work needs a minimum budget wherever it runs, add
`memory_floor_mib` to the initiator's private configuration. It accepts
the same `projects`, `kinds`, `capabilities` and `heavy` rules as the worker.

```json
{
  "memory_floor_mib": {
    "kinds": {"compile": 8192},
    "capabilities": {"compiler": 12288}
  }
}
```

With this example, `--kind compile` gets at least 8192 MiB. A worker that
already assigns 16384 MiB keeps the higher budget. An explicit `--mib`
overrides both settings. Each peer uses its own initiator rules when
sending orders, independently of its worker defaults when receiving them.

Project floors apply only when the sender knows the project. Supply
`--project sample` or use a project context the sender can identify.
A worker's `default_project` alone cannot trigger an initiator rule.

## How placement uses the budget

Automatic placement asks workers to size the order using its project and
workload labels. A worker returns the matching budget and keeps its rules
private. Only the destination receives the task text and input bundle.
Orders to a named worker go directly to it. When an initiator rule matches
and `--mib` is omitted, Rally first asks just that worker for its applicable
default. For older workers Rally uses the advertised `default_mib`. The
sender submits the larger of the default and its minimum. It saves the
matched minimum with the request so a retry keeps the same floor even if
the initiator's configuration changes.

During a rolling upgrade an older sender service can retry orders with
saved routes. For a new request still waiting on placement or a memory
lookup, run `rally receipt REQUEST_ID` with the updated CLI or restart the
sender service on the updated release. This keeps an older sender from
placing an order without its memory floor.

* `node.max_mib` is the largest budget the worker can admit per task. If
  the budget exceeds this value, Rally excludes the worker from automatic
  placement. A targeted task keeps its ID and waits on that worker with
  both amounts in the reason. Rally never shrinks the order to fit.
* `node.reserve_mib` leaves room for the system. The load response's
  `spare_mib` subtracts that reserve and the memory granted since the last
  probe (`pending_mib`). A new probe uses measured free memory again.
  A group can start in stages. With 16384 MiB spare and a budget of 8192
  MiB per agent, at most two members of a six-agent order can start in
  that cycle. The others may show `granted since probe` until the next
  reading. They keep their task IDs.
* On Linux, each session visible to `tmux list-sessions` under the receiver
  account consumes a worker slot, including unrelated sessions. Running
  the receiver or a collector inside tmux can fill a small worker. A user
  service avoids taking a tmux slot. Check `occupied` and `slots` in
  `rally load` before adjusting `node.slots`.
* Slots, provider capacity, harness currency and required capabilities
  still apply. Automatic placement excludes workers where every pool
  for the selected model lacks a required capability or registration,
  has an invalid allocation or has a zero share. A busy worker with
  a positive share can still queue tasks. A named target also accepts
  tasks and reports admission blockers.
* Only dependencies listed in `node.required_registrations` gate
  admission. Other skill or server differences in `node.sync` produce
  [registration warnings](sync.md).

On Linux the budget sets the task scope's memory limit. On
[native macOS](native-macos.md#what-the-supervisor-verifies) it guides
placement and the supervisor checks sampled usage. Commands started
outside Rally have their own limits. For memory failures, compare the
task's recorded budget and measured peak before changing defaults.

## Plan parallel work

Give Rally the resource requirements for a batch. Leave prompts and
attachments out. Run a preview from any sender.

```sh
rally plan --file - --human <<'JSON'
{
  "version": 1,
  "jobs": [
    {"id": "review", "project": "sample", "scope": "read-only"},
    {"id": "build", "project": "sample", "kind": "build", "heavy": true,
     "target": "node-a", "mib": 4096}
  ]
}
JSON
```

The plan accepts 1–32 uniquely named jobs in up to 128 KiB. Specify
project, repository, worktree and branch, task kind, capabilities, budget
and execution settings as for a single order. Use one row per task.
Exit 0 means the whole batch fits at this check. Omit `--human` to
compare per-job `preflight` and `worker` choices, `blocked` reasons, the
greedy assignment and the solver's stopping condition. The preview sends
no work, creates no receipt and reserves no slots.

Rally builds a binary integer program. Each eligible job and worker pair
has a 0 or 1 decision. A job uses at most one machine. Session slots,
spare MiB after reserves, verified provider capacity and an exclusive lock
for each named project worktree are hard constraints. An explicit machine,
model or capability requirement stays fixed. Meter percentages never turn
into extra slots. If readings disagree, the planner uses the more
restrictive capacity. Each task still needs fresh admission at launch.

First maximize the number that fit. Then prefer more resource headroom
and spread work across free slots. Each additional job on the same
machine costs more, with a larger increase when fewer slots are free.
A flexible review can move to a laptop so a desktop with one free
slot can run a pinned build. Identical jobs with independent machine
budgets take the cheapest successive slots without searching permutations.
Other batches use branch and bound with a feasible greedy plan. It stops after
50,000 search nodes or 250 ms of search time and reports `optimal: false`
if it hit a limit. Network checks run before this budget.

A [coding workflow](coding.md) also solves a fresh batch at dispatch for
its new, automatic first steps. The first step to query the fleet supplies
the joint snapshot. Each order checks the proposed worker against its own
live reading before saving a route. If eligibility or the memory budget
changes, the sender uses ordinary placement. Jobs that do not fit together
can still queue. The worker grants resources at launch.

A standalone `rally plan` stays read-only. Neither its output nor a
workflow preview can submit work or override a named destination.
Independent `submit` calls do not share a batch. A multi-agent order stays
together on one worker.

### Learn from previous memory use

For coding, review, build, compile and test jobs, a worker can return
`memory_history` in a placement preview. It uses the same task kind, heavy
flag and exact memory budget across the last 256 attempts on that worker
within 30 days. At least five measured completions or out-of-memory exits
are required. With five successful peaks, `p90_mib` estimates the 90th
percentile of successful peak memory use. Out-of-memory exits are counted
separately because the budget can truncate the measurement.

Both automatic selection and batch planning add a small cost for repeated
out-of-memory exits. After two such exits, the cost is the observed fraction
of measured outcomes, capped at 0.25. Missing, expired or mismatched hints
have no effect. No budget, hard limit, slot count or requested setting
changes. Cancellations never train this estimate. Their verified final
counters still appear in the pressure report. A cancelled task stays
cancelled even if its process later exits successfully.

## Compare load policies

`rally pressure --fleet --human` summarizes the latest 256 attempts per
authorized worker by kind, heavy flag and budget. Use `--target node-a`
for one worker. The JSON includes observation counts for delay from task
creation to the first grant, CPU and memory pressure at admission, measured
peak memory and out-of-memory kills. A missing reading stays unknown.
An empty history supplies no evidence of safety.

The live one-minute load ceiling still applies. The `pressure_shadow`
field in `rally load` compares it with a rule that would wait only after
three high readings at least 15 seconds apart within two minutes.
A new or interrupted history may be unknown. For a first attempt delayed
only by load, `earlier` measures seconds from the first opportunity under
that rule to the actual grant. A shorter wait is hypothetical. The report
cannot predict contention after an earlier start or justify a limit change
on its own. For heavy builds, budget for the entire task, including child
processes. A compiler's own memory setting covers only part of that cost.

## Read a worker's capacity

`rally load` reports several independent limits. A worker can have free
RAM and still be unable to start another task. Compare `load`, the
one-minute system load average, with `node.max_load`. Equality or a
higher reading blocks new starts. Check `occupied` against `slots` and
the task's budget against `spare_mib`. A limit on one machine leaves
the others unchanged.

Run `rally load --human` to see the actual reading beside each limit.
The **Host gate** describes the current decision. **Resource diagnostics**
adds the measurements behind it and any advisory signals. For example,
high load can block a start even when the worker has free RAM and session
slots. Use `rally preflight` to check a specific order and provider.

In JSON, `diagnostics.current` contains the current host refusal codes
and any elevated CPU or stall signals. `diagnostics.sustained` lists
signals present over three independent readings at least 15 seconds
apart within two minutes. The worker keeps this small window in memory.
A new dashboard tab or CLI poll adds no observations. A clear reading
breaks the streak. Missing evidence, a policy change or a receiver
restart resets the window.

The advisory thresholds are 90% CPU busy and 10% stall time for CPU,
memory or I/O. They never add a gate or relax an existing limit.

The worker also reports available telemetry for placement and diagnosis.

* `cpu_pct` is CPU busy time over a sampling interval. `total_mib`,
  `swap_total_mib` and `swap_used_mib` describe physical memory and swap.
* On Linux, `cpu_pressure_pct`, `memory_pressure_pct` and
  `io_pressure_pct` are the kernel's 60-second averages of time with at
  least one task stalled on the corresponding resource. A busy CPU and
  tasks waiting for CPU time are different signals.
* A pool's `quota_pct` is the smallest remaining percentage among its
  validated windows. `quota_resets_at` is the reset of that window.
  For a measured zero it is the last reset among all exhausted windows.
  `quota_at` records the observation time. `quota_until` is the earlier
  of its freshness deadline and the first window reset. These times
  are Unix seconds. Missing or expired percentages are unknown. A
  zero reading or provider refusal blocks admission.
* A single verified window marked `window_minutes: 10080` also supplies
  `weekly_pct` and `weekly_resets_at`. The weekly value is unknown
  when the duration is missing or ambiguous. `rally load --human`
  shows both percentages with their reset times in UTC. For example,
  a worker with 70% of its week left and 0% in a shorter window
  waits for a fresh reading before taking more work. Workers may
  share a login, so their percentages cannot be added together.
* Measured pools can report `provider_slots` and a `worker_share`.
  With the [active login collector](collector.md), `provider_slots`
  stays null and the worker uses its own session limit. A valid
  provider reading never overrides a worker limit.

Automatic placement prefers eligible workers with more headroom. It
considers remaining quota, CPU activity, resource pressure, load
relative to the limit, occupied slots and the fraction of spare RAM
the task would need. Heavy work gives the host measurements extra
weight. Missing optional metrics add no hard limits. The receiver
checks admission again before every grant.
