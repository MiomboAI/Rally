---
name: rally-setup
description: Set up Rally peers to send orders and view fleet activity. Enable receiving and execution on workers.
---

# Set up Rally

Use [the peer guide](../../docs/peers.md) and [spec](../../SPEC.md).
Every peer can send orders and see fleet activity. Only workers need a
receiving service. Peers exchange orders directly. Ordinary local work
stays independent of Rally.

1. Give every peer the CLI and a private roster. Use `rally init --help`
   for setup options or configure the roster manually. Map `members` to
   stable device identities and list execution hosts in `workers`. Older
   rosters without this list discover workers by querying all members.
2. On workers only, set up private local storage for SQLite and evidence,
   the pinned launcher, resource limits, canonical repositories and fresh
   provider observations. Use disjoint allocations for shared accounts.
   Start the receiver and verify worker identity and current harnesses.
3. Run `rally doctor --live`, `rally load --human` and `rally list --human`
   from any peer. Check the roles and compare capacity with the worker settings.
   Send [a direct order](../../docs/requests.md) and save every task ID.
   Confirm another peer can see the task, settings, scope and progress.
   Verify a receipt retry returns the same IDs.

Give each orchestrator the output of `rally instructions --guide`.
Alternatively, load the [Rally skill](../../tools/skills/rally/SKILL.md).
Use [read-only diagnostics](../../docs/instructions.md) to check for
conflicting older guidance. Keep home instructions with their owner.

Preserve existing sessions, pending sends and evidence during migration.
Keep credentials and deployment data outside the repository. Use the
deployment's own procedures for administration and each project's release
process for publication. Rally assigns no special release role to any peer.

## Optional external services

If the deployment uses a separate automation desk, follow its
[operator guide](../../tools/dispatcher/README.md) for scheduled submissions,
report collection, watchdogs and desktop operations. An automation that
submits a task uses the same client and authority as every other peer.
