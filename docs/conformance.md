# Verify a Rally deployment

## Peer checks

Use a disposable project and a private test input. The
[acceptance checks](../SPEC.md#6-acceptance-checks) apply with only a
CLI and a worker, plus a second peer to verify shared visibility.

1. From an initiator-only peer, run `tools/rally load`. Match the
   machine roles to the roster. An initiator-only machine should have
   no slots or availability error even with its inbound port closed.
2. [Send a task](requests.md) to a named worker. Record the request and
   task IDs. Disconnect the sender after acceptance and check the same
   task from another peer with `list` and `status`.
3. Check the observed harness version, settings, scope and limits.
   Inspect any blockers. Verify that the originating peer can retrieve
   private results and others can see only task metadata.
4. Repeat with a worker as the initiator. Test automatic placement and
   confirm that an initiator-only peer never receives a task. Recover a
   lost receipt with the original key and confirm the task count is unchanged.

## Optional service audit

For the peer service, use [Rally status and load](requests.md). The desk
audit checks the automation service, its own store and outbound worker
routes. A passing audit alone cannot establish direct peer connectivity.

From the coordinator checkout, run the following command after the
dispatcher completes a cycle. Retain its JSON output privately.

```sh
python3 -I tools/dispatch.py --config dispatcher.json conformance
```

The report includes the observation time, checks by subject, and the
number passed out of the total. Only a complete pass returns success.
The audit probes workers and reads current state. It never starts a
lane, runs the repair queue, or changes a task.

## Interpret the checks

- **Desk** requires an enabled, running service with a completed cycle
  within three configured intervals or two minutes, whichever is longer.
  The grace period allows a normal worker probe to outlast a short
  polling interval. Verify external scheduler persistence separately
  using the [restart procedure](supervision.md).
- **Store** checks SQLite integrity, relationships between tasks and
  attempts, and the launch, scope and result evidence for accepted work.
  A verified proof answer can arrive while the interactive process still
  occupies its reservation. Recover uncertain launches before retrying.
- **Inventory** requires at least one worker,
  the recorder and the meter source. Every configured node receives its
  own identity, policy, currency, capability and registration checks.
  In this optional desk inventory, configure an unenrolled macOS host
  as `probe` with `light_only` true, one slot and no launcher or launch
  helper. These fields describe advisory probes. They do not grant
  execution capacity. A [native macOS worker](native-macos.md) must
  prove its enrolled identity, configured slot count, work class, pinned
  release and operating system controls. Verify `session_policy` is
  `protect-all` and the identity is distinct from the desk and other nodes.
- **Request exchange** checks the [report collector](requests.md#operational-reports)
  on every enrolled node. Inspect worker names, times and `report_alerts`
  in `requests.json`. After enabling a route allow a complete exchange.
- **Home layout and project inventory** require current evidence for each
  node under its [filesystem declaration](filesystem.md). Strays, unexpected
  skill roots, incomplete Git coverage and missing target registrations
  fail these checks. Each clone's linked count must match the records
  attributed to it, and a target must belong to its declared project.
  A directory with no regular worktree marker requires review.
  Inspect `dispatch hygiene --summary` for counts and
  `dispatch hygiene --plan` for the private dependencies.
- **Registration** compares [declared views](sync.md) with live observations.
  An omitted or empty map covers no managed registrations. Confirm
  intended coverage by reviewing declarations on every node.
- **Policy and provider access** checks workers against declared adapter
  capabilities and meter evidence. A busy worker can conform while
  unavailable for new tasks. Inspect `unavailable` and `tools/rally load`
  before drawing conclusions about free capacity.

A passing score cannot establish worktree contents, helper behavior,
actual confinement, delivery or recovery. Verify those separately with
a direct order and the [dispatcher proofs](../tools/dispatcher/README.md).
After a failure, inspect `probe`, `repairs`, `service-status` or
`status ID` as applicable. Correct the cause and repeat the audit.
