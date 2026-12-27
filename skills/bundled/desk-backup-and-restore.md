# Preserve and recover desk state

This procedure applies only to the optional automation desk. Back up
worker stores and initiator receipts separately.

Before a desk deployment change, pause scheduled submissions, run
`dispatch stop` and wait for `dispatch service-status` to show that
the process has drained. Quiesce other desk writers. Preserve the
private configuration, SQLite database with its write-ahead log,
checkpoint vault, service settings and evidence together on protected
storage. Never include worker credentials or publish the backup.

Verify the saved SQLite copy in isolation with `PRAGMA integrity_check`.
Check the checkpoint objects against task records. Keep the dispatcher
disabled during this inspection. If a restore is needed, keep a copy
of current state, including any work recorded after the backup.

Before `dispatch start`, reconcile all intervening launches and external
effects with workers and their destinations. A stale backup can omit an
already sent request. Stop if any send is uncertain. Verify the recovered
queue and exactly one running desk service before re-enabling triggers.
