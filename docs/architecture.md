# How Rally places and tracks work

Every peer can submit work and inspect task metadata. Only workers run
receivers. A worker owns its SQLite store and scheduling loop. The
initiator keeps the request key, route and receipt. Neither side needs
a third machine to accept, run or observe a task.

The roster identifies every peer in `members`. The `workers` subset
describes which machines can receive work. An initiator-only peer has
the same submission authority and visibility as any other member.
The CLI shows its role without connecting to it or counting it as idle.

```text
initiator                  destination
load      ──────────────→  capacity and queue snapshot
submit    ──────────────→  commit source + key + task IDs
receipt   ←──────────────           ↓
                            local meter and admission
                                     ↓
                            reserve attempt and claim launch
                                     ↓
                            recorder → permit → rally-run
                                     ↓
                            interactive session in confinement
                                     ↓
list, status, result  ←──  observer → SQLite evidence
```

## Decisions and failure boundaries

1. The [client](../tools/dispatcher/client.py) keeps explicit targets.
   For automatic placement it queries workers concurrently, selects settings
   independently of free quota, and chooses a destination. It persists
   the order and selected destination before sending. The
   [transport](../tools/dispatcher/mesh.py) maps tailnet device identities
   to the private roster on both ends. A source cannot set its own identity
   in a request field.
2. The [destination](../tools/dispatcher/peer.py) verifies any private
   packet and commits every task in the group with the source's request
   key. A lost reply can be reconciled with that key. Cross-machine
   failover after an uncertain send risks duplicate work. Retry with the
   same key at the original destination.
3. The [engine](../tools/dispatcher/engine.py) reconciles active attempts,
   refreshes local evidence and applies [placement](../tools/dispatcher/placement.py).
   Worker and provider limits are local. Disjoint shares of a shared
   account bound total usage even when peers cannot contact each other.
   An unavailable pool or stale installation leaves a visible blocker.
4. The [store](../tools/dispatcher/store.py) serializes reservations with
   immediate write transactions. Each attempt has a generation and run ID.
   A launch claim and the digest of the exact arguments precede the local
   recorder guard, which consumes the projection once. A stale generation
   cannot complete a new attempt. A unique index permits only one successful
   attempt per task.
5. [Worker admission](../tools/dispatcher/permit.py) binds identity, checkout,
   branch, expiry, executable and settings. On Linux the scope checks its
   kernel limits before invoking the sandbox. A [native Mac worker](native-macos.md)
   uses a private tmux server, sandboxed child and resource readbacks.
   Both require a denial check before starting an agent.
6. The [observer](../tools/dispatcher/scope.py) runs outside the workload
   group and records execution evidence, memory samples and the outcome.
   Its last sample may predate an abrupt exit. The reservation remains
   until observed exit, including when a proof result arrives earlier.
   Reconcile uncertain launches with the original run ID. Never launch
   again solely because a reply or session is missing.

## Optional clients

The [dashboard](dashboard.md) queries the same worker metadata as the CLI.
It creates no tasks and owns no task state. Its optional terminal view
opens a separate WebSocket for a specific running attempt. The HTTPS
dashboard verifies the viewer’s Tailscale login. Each worker checks
the dashboard host’s enrolled device identity against `terminal_hosts`.
Every process on a trusted host shares that identity.

The worker verifies the running attempt, pane identity and confinement
before sharing output or forwarding keystrokes. On Linux it checks the
supervised process and its cgroup. On [macOS](native-macos.md#task-terminals)
it checks the native receipt and uses only the attempt’s private tmux
socket. Closing the view detaches the control client and leaves the
harness running. A loopback HTTP client can only see live metadata.
The demo simulates both views locally.

An [orchestrating agent](orchestration.md) acts through the initiating
peer. It can attach an agent label, workflow ID and parent task ID to an
order. These fields describe relationships only. The worker still derives
the source from the connection and deduplicates by source and request
key. Each worker commits its own orders independently. The agent tracks
partial deliveries and collects private results at the origin.

## Effects and recovery

A remote publication can succeed just before its acknowledgement is lost.
Use a stable task-relative key, claim before sending and reconcile a
pending effect with its destination. The task result constraint alone
cannot guarantee exactly-once external delivery.

The [sender](../tools/dispatcher/rebalance.py) can reconsider a confirmed
automatic group before its first reservation. It persists one candidate
per move. The [old worker](../tools/dispatcher/reassignment.py) serializes
release with admission, withdrawal and correction. It marks all siblings
`moved` in one transaction and keeps the original submission for duplicate
requests. The new worker checks the release with that worker over the
authenticated connection, including the origin, project, request key,
successor, IDs and a digest of the exact settings and content. It reuses
the IDs and records the previous owner. A lost acknowledgement is
recoverable at the same destination. During an outage an order can wait
between owners. A sender withdrawal follows durable releases.

Direct orders do not opt into automatic cross-machine replay. A native
resume stays on the original machine. If a worker becomes initiator-only,
keep its receipts and reconcile outstanding attempts before moving work.
A change in role alone cannot prove whether a previous order started.

## Trust and privacy

Trust every registered device to issue fleet orders. Protect each account,
local roster, provider evidence and installed launcher accordingly. Keep
enforcement code outside project write grants. A one-use permit prevents
accidental reuse. It cannot protect an unrestricted account against itself.

The Linux sandbox limits project writes to the selected checkout for coding
or removes project write access for reviews. Scratch, runtime state and
private review returns use separate grants. The sandbox permits reads and
reachable privileged services may act outside it. Separate mutually
untrusted users at the OS or machine level. Keep secrets out of task briefs,
input packets, reviews and checkpoints.

Fleet status combines live metadata from each destination. Check unavailable
members before drawing conclusions about total capacity. Preserve private
backups of every destination store and source receipt directory.
