# Review interrupted work

When a worker restarts or disappears, inspect `tools/rally status ID`.
For an uncertain submission use `tools/rally receipt REQUEST_ID` from
the original source.
Compare the current generation, run identifier, launch effect and last
worker observation. An ambiguous send must stay reserved until reconciled
with that run. Never recreate the session or submit a duplicate.

A native resume stays on the original worker. Direct orders do not
enable cross-machine replay. For an optional desk recovery exercise, check checkpoint
identity and `dispatch why ID` on the desk. Replay
requires a verified snapshot and a fresh eligible target. Respect backoff,
the two-retry budget and repeated-failure stop. After memory exhaustion,
verify that the replacement can accept the increased limit.

Close when one generation succeeds and its output checks pass. Report
unresolved effects or missing recovery inputs to the task owner.
