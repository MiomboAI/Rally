# Review storage pressure

If using the desk add-on, run `dispatch hygiene --summary` and inspect the private
[filesystem report](../../docs/filesystem.md) for every affected node.
Match the first observation in `latest.json` to the producer's working
directory and output settings. Correct those settings at the source.

On a storage alert or the daily hygiene pass, inspect the dispatcher's
private `hygiene.json` for each worker. Compare cache size and worktree
growth with available storage using approved local monitoring. Distinguish
a failed inventory from zero usage. Check desk storage for SQLite,
checkpoints, service output and evidence separately.

Report candidate paths, ownership, age and expected savings privately.
Preserve dirty work, logs needed for reconciliation, user data and
protected roots. Never delete files or rotate active state as part of
this review. Validate the next inventory after any authorized correction.
