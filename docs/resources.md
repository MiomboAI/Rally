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

## Read a worker's capacity

`rally load` reports several independent limits. A worker can have free
RAM and still be unable to start another task. Compare `load`, the
one-minute system load average, with `node.max_load`. Equality or a
higher reading blocks new starts. Check `occupied` against `slots` and
the task's budget against `spare_mib`. A limit on one machine leaves
the others unchanged.

The worker also reports available telemetry for placement and diagnosis.

* `cpu_pct` is CPU busy time over a sampling interval. `total_mib`,
  `swap_total_mib` and `swap_used_mib` describe physical memory and swap.
* On Linux, `cpu_pressure_pct`, `memory_pressure_pct` and
  `io_pressure_pct` are the kernel's 60-second averages of time with at
  least one task stalled on the corresponding resource. A busy CPU and
  tasks waiting for CPU time are different signals.
* A pool's `quota_pct` is the smallest remaining percentage among its
  validated windows. `quota_resets_at` is the reset of that window.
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
