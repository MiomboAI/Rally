# Check a release across machines

Run outside a project sandbox. Any enrolled peer can verify releases
when the workers grant it read access. The dashboard can stay closed.
Direct orders remain independent of these checks.

```sh
rally verify --workers --human
rally verify --fleet --human
rally verify --target node-a --revision "$release" --human
rally reconcile --fleet --human
rally pressure --target node-a --human
```

Use the full Git commit ID for `release`. Without `--revision` the check
uses the calling CLI's revision. Run from that release to compare the
bundled skill against an independent copy. Omit `--human` for JSON.
Keep reports private. The commands use the existing receiver connection
and never require a public service or a test session.

### Grant verification only

A worker owner can add a peer to `verify_hosts` in that worker’s
private roster. For example, to let `laptop-a` verify this worker, add
the following top-level field alongside `members` and `workers`.

```json
{
  "verify_hosts": ["laptop-a"]
}
```

Apply a reviewed roster change when it is safe to restart the receiver.
The default is no additional readers. This grants just the release,
registration and meter health check. It grants no terminal, inventory
listing, pressure history, reconciliation or write access.
[Inventory hosts](inventory.md#enable-a-dashboard-host) retain their
existing capabilities, including verification. Use an inventory host
for `reconcile` and `pressure`.

`--workers` checks exactly the receivers in the roster. A worker
that is offline, denies the check or cannot supply evidence keeps the
check from passing. `--fleet` also requires every sender-only peer to
be verified. Remote senders have no listener, so a check from another
peer reports them as unchecked. Verify each sender locally with
`rally verify --target NAME --human`. Never count worker coverage as
proof of a sender install.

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

## Local owner repairs

Run these commands as the account that owns the affected Linux worker,
outside a project sandbox. Rally checks the private default roster and
the worker's local device identity. There is no remote or fleet apply.
The dashboard shows registration history and has no repair control.

Start with a read-only preview. Inspect every selected entry and copy
the complete plan ID. Repeat the command with the same options and
`--apply "$plan"` only after deciding to make those exact changes.
Omit `--human` for JSON. An explicit selection must qualify in full.
Without selectors the preview covers all eligible local entries.
Repeat a selector to limit a batch. A changed plan stops before applying.
Rally rechecks each entry during the batch. If a later entry fails,
earlier changes can remain. Inspect the current state before retrying.
Only one repair can apply at a time. Previews and quota collection
remain available while the worker owner applies a plan.

### Cancelled Pi reviews

Use this when `rally status` says a cancelled review still holds a slot.

```sh
rally repair reviews --task "$task_id" --human
rally repair reviews --task "$task_id" --apply "$plan" --human
rally status "$task_id" --human
```

Rally checks the cancelled attempt, its original admission receipt,
the detached single-pane terminal and the confined process group.
Only a verified read-only Pi process with a graceful exit handler and
no child workload qualifies. Attached, running, saved, resumed and
write-enabled sessions stay untouched.

Apply records a private one-use request under
`~/.local/state/rally/review-exits/` and sends one SIGTERM through a
Linux process descriptor. There is no forced exit, signal to a process
group or automatic retry. An interrupted request may remain unconfirmed.
The receiver keeps the slot reserved until it verifies exit. Check
`draining` in status and the reserved count in `rally load --human`.
The cancelled task and any saved output remain in the worker's ledger.

### Existing Rally skill links

Use this for an existing bundled link without a matching receipt.
For example, to review the shared discovery directory, run

```sh
rally repair skills --harness shared --human
rally repair skills --harness shared --apply "$plan" --human
rally verify --target node-a --human
```

If group write blocks adoption, preview again with
`--secure-directories`. Review every displayed directory and mode
before including that option on apply. It removes only group write
from the listed owner-controlled directories when the owner's primary
group is private. It never walks the contents recursively. Other
group members, access control lists, world write, special mode bits
and redirected directories require manual review.

Rally checks the published launcher, installed CLI and both skill
copies. A direct, owner-controlled link in a standard discovery
directory must point to a published skill with identical contents.
Custom overrides, extra files, changed contents and missing links
are skipped. A confirmed adoption advances an older pin and records
ownership for future upgrades. An already current link keeps its inode.
Allow the next worker probe to refresh the registration report.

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
