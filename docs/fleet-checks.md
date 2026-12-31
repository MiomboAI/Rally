# Check a release across machines

Run these checks outside a project sandbox on a trusted peer already
listed in each worker's [inventory hosts](inventory.md#enable-a-dashboard-host).
The dashboard can stay closed. Workers still accept direct orders if
inventory is unavailable.

```sh
rally verify --fleet --human
rally verify --target node-a --revision "$release" --human
rally reconcile --fleet --human
rally pressure --target node-a --human
```

Use the full Git commit ID for `release`. Without `--revision` the check
uses the calling CLI's revision. Run from that release to compare the
bundled skill against an independent copy. Omit `--human` for JSON.
Keep reports private. The commands use the existing inventory permission
and never require a new port, a public service or a test session.

## Read the result

* `verify` compares the installed command, running receiver and pinned
  launcher. It checks declarations against the latest probe and local
  files, reads the actual Rally skill targets and contents, and checks
  provider observations. Verified exhaustion is a healthy measurement.
  A healthy release can still be unable to run a job.
  A link with `unsafe_directory: true` has a directory in its path
  that is owned by someone else or writable by a group or other users.
  The check covers the skill directory and its ancestors up through
  the account's home directory. Review local sharing requirements
  before changing permissions. The report never exposes local paths.
* Unreachable, unsupported, denied and incomplete checks remain visible.
  A sender with no receiver is `sender-unchecked` from another machine.
  Run `rally verify --target NAME` on that sender to check its own CLI.
  A partial fleet never gets a successful verification exit status.
* `reconcile` builds a live registration index from declarations, staged
  catalog entries, receipts and discovery. Each entry shows who manages
  it. A baseline belongs to the worker configuration. Inventory owns only
  a matching receipt. External, overlapping and unverified entries stay
  in place. File discovery cannot prove what a fresh agent session loads.
* `pressure` shows [workload measurements](resources.md#compare-load-policies).
  Use `rally preflight` for the current reasons a specific task may wait.

## Apply reviewed updates

The default is a preview. Inspect `updates`, `review` and the coverage of
the target. A complete Linux preview with eligible updates includes a
plan ID. Copy it from that target's current result.

```sh
rally reconcile --target node-a --human
rally reconcile --target node-a --apply "$plan" --human
rally reconcile --target node-a --human
```

The plan binds the machine and exact update selections. Rally recomputes
the plan, rechecks each selection on the worker and reads the inventory
again. A lost reply or ownership change stops the batch. Earlier confirmed
updates can remain, so preview again before proceeding. Repeating a clean
preview yields no changes. There is no fleet-wide apply, installation,
removal or takeover. Only updates to existing inventory-owned skill and
MCP registrations qualify. Baseline links follow their own release
procedure. Native macOS stays read-only for this command.

## Roll out a pinned revision

1. Save a fleet check, active and queued order IDs, the previous release
   and launcher, and the private roster. Diagnose any missing coverage.
2. Start with one idle worker. Follow [install and upgrade](peers.md#install-and-upgrade)
   for the approved Git revision and the [receiver procedure](peers.md#run-the-worker-receiver).
   Check that no attached terminal or running task would be interrupted.
3. Verify that worker from the new release. Compare its inventory and
   meters against the baseline. Check original receipts and run a
   representative read-only preflight. Stop on a regression.
4. Advance one group at a time. Keep previous releases available for
   rollback. Repeat the fleet check and confirm sender-only machines
   locally. Preserve operator-managed links for separate review.
