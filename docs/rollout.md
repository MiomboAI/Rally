# Managed worker rollout

This optional procedure applies to deployments that use a separate fleet
management service. For a standalone deployment, use the
[local worker instructions](peers.md#configure-execution-on-a-worker).

Use this procedure to stage and verify the worker code and pinned launcher.
Complete [peer setup](peers.md) on each member separately. A stopped
automation desk has no effect on direct peer activity. Inspect `tools/rally load`
and `tools/rally list` before changing execution hosts. Preserve live
sessions and pending orders.

Run from the coordinator checkout with the private `dispatcher.json`. Stop
new submissions. Use [the stop procedure](supervision.md) and confirm
`enabled` and `running` are both false. Keep the previous reviewed config
and evidence in private storage. Each registry row needs these values.

| Key | Requirement |
| --- | --- |
| `worker` | Absolute path to `$HOME/projects/rally/Rally/tools/dispatcher/worker.py` on the worker, with the worker's home expanded |
| `worker_name` | Exact worker `uname -n` if different from the registry key |
| `os` | `Linux` or `Darwin` |
| `helper` | Registered guarded helper argument vector |
| `protocol` | `run` for framed helpers, otherwise `argv` (default) |
| `launcher` | For execution workers, absolute path to the reviewed version's `rally-run`, set below |

Each worker must already have a clean canonical clone on `main` and a
working `origin`. Linux workers and dedicated macOS worker accounts also
need an existing installation. Rally checks `~/.local/share/rally-tools/`
for the installer's `installation.json` receipt or the older
launcher script (`tools/rally_run.py`, pre-rename `tools/fh_run.py`). For a first installation, follow the
[peer guide](peers.md).

An [enrolled macOS worker](native-macos.md) using an existing login locks
its private enrollment file to publish the verified release directly from
the checkout. A probe-only desktop verifies the checkout without publishing
a launcher. macOS updates reject tracked deletions, renames and file type
changes. To cross the launcher rename on macOS, stage the approved
revision from the main branch in a separate linked checkout. The old
checkout keeps its scripts. A fast-forward stops at conflicting ignored
files. Registration maintenance only [adds missing links](sync.md).
Preserve active sessions and workspaces throughout the rollout.

## Select the receiver

On managed Linux workers, use the [user service](peers.md#run-the-worker-receiver)
with the [managed override](../templates/rally-managed.conf). The override
starts the receiver from the canonical checkout that `rollout --apply`
updates. It works with both the installer receipt and the older launcher.
The standalone CLI keeps its own revision.

For first setup, copy the override from each worker's checkout before
enabling the service. Review existing local overrides before replacing
one. For a running service, defer its restart until the cutover.

```sh
mkdir -p "$HOME/.config/systemd/user/rally.service.d"
install -m 600 templates/rally-managed.conf "$HOME/.config/systemd/user/rally.service.d/managed.conf"
systemctl --user daemon-reload
systemctl --user cat rally.service
```

Confirm the final `ExecStart` uses `projects/rally/Rally/tools/request.py`.
If you choose the standalone unit without the override, run
`python3 -I tools/install.py --upgrade` from the updated checkout on each
worker at cutover. Publishing a launcher alone leaves the CLI link unchanged.
On macOS, check the receiver command in the local service configuration
and follow the [native worker guide](native-macos.md).

## Verify a candidate before merge

Keep production on `main`. Run this block from a clean desk worktree at
the reviewed branch tip. Choose the intended branch, a disposable project
and a Linux target for the provider exercise. Pause scheduled submissions and the production watchdog
trigger. Require an empty queue and no active or draining attempts before
switching configurations. Stop the desk loop and verify both flags are false.

```sh
set -eu
umask 077
BRANCH=review/example
PROJECT=sample
TARGET=node-a
REV=$(git rev-parse HEAD)
POLICY="$HOME/workspace/rally/dispatcher.json"
test -z "$(git status --porcelain)"
dispatch() { python3 -I tools/dispatch.py --config "$POLICY" "$@"; }
dispatch queue
dispatch history
dispatch stop
dispatch service-status
```

Each guarded helper fetches `refs/heads/$BRANCH` from `origin`. Its tip
must equal `REV`. Each worker creates or verifies a clean detached
`projects/rally/worktrees/Rally+candidate-<revision>` linked
to its existing clone. Execution workers publish the versioned launcher
outside project workspaces. Probe-only desktops verify the linked worker.
Save the evidence.
Repeat staging for any new revision.

```sh
REPORT=$(dispatch rollout "$REV" --stage "$BRANCH")
printf '%s\n' "$REPORT"
EVIDENCE=$(printf '%s\n' "$REPORT" | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["evidence"])')
REVIEW=$(python3 -I - "$POLICY" "$EVIDENCE" "$REV" "$BRANCH" <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path("tools").resolve()))
from dispatcher.rollout import candidate_config
from dispatcher.store import Store
from dispatcher.supervision import status
policy, evidence, revision, branch = sys.argv[1:]
config = json.loads(Path(policy).read_text())
report = json.loads(Path(evidence).read_text())
root = Path(config["state"])
service = status(root)
if service["enabled"] or service["running"] or (report["revision"], report["stage"]) != (revision, branch):
    raise SystemExit("pause scheduling and verify the intended branch tip")
store = Store(root / "dispatcher.sqlite")
try:
    review = candidate_config(config, report, store)
finally:
    store.db.close()
path = root / ("review-" + revision + ".json")
with path.open("x") as stream:
    json.dump(review, stream, indent=2)
print(path)
PY
)
printf '%s\n' "$REVIEW"
candidate() { python3 -I tools/dispatch.py --config "$REVIEW" "$@"; }
candidate inspect
```

Point the private recorder guard at **the same review policy** printed
above. The candidate uses the existing desk store. Keep
production triggers paused. Start the candidate service and wait for
`last_cycle` in `candidate service-status`. Use the review policy for
manual watchdog ticks. Choose two distinct eligible Linux workers for
the synthetic drill. The last proof uses the authorized provider.

```sh
candidate start
candidate service-status
candidate proof node-a node-b
candidate real-proof --project "$PROJECT" --target "$TARGET"
candidate history
```

Keep the evidence files. The interactive proof retains its reservation
until normal exit. Wait for `draining` to reach zero. On uncertain completion
inspect the original task and use `candidate real-proof --task "$TASK"` to
verify it again. Avoid submitting another task. Require an empty queue and
no outstanding attempts or repairs before switching back.

```sh
candidate queue
candidate history
candidate repairs
candidate stop
candidate service-status
```

Wait for both service flags to be false. Restore the recorder guard's
production policy path. Keep scheduling disabled through the post-merge
rollout. Preserve worktrees, releases, review config and store.

## Apply and verify

Use the full reviewed commit on the desk. Verify the desk checkout matches
the intended commit before starting. The example assumes a desk checkout
at the reviewed revision and a private `.dispatcher` state directory.
Run in one shell.

```sh
set -eu
umask 077
REV=$(git rev-parse HEAD)
git diff --exit-code HEAD -- tools templates/rally-lane.scope.in
dispatch() { python3 -I tools/dispatch.py --config dispatcher.json "$@"; }
dispatch rollout "$REV" --apply
```

This reaches every configured node through its existing helper. Each node
checks its identity, platform, path, branch and clean status. Apply fetches
`origin main`, requires the revision on that history and fast-forwards only.
Execution workers stage Git blobs for `tools/` and `templates/rally-lane.scope.in` outside
project workspaces, verify their hashes and executable bits, then publish
the versioned directory with a relative `rally-run` symlink. The global launcher
and existing releases remain untouched. A failed run may leave a partial
fleet upgrade or an unpublished staging directory. Keep scheduling paused,
resolve the failed rows and repeat the same command.

After every row passes, select the release in the private configuration.
The following block saves the prior config once per revision. Keep the
backup and the temporary file on the same private filesystem as the config.

```sh
python3 -I - "$REV" <<'PY'
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path("tools").resolve()))
from dispatcher.rollout import targets
revision = sys.argv[1]
path = Path("dispatcher.json")
previous = path.read_bytes()
config = json.loads(previous)
state = Path(config["state"])
for node in config["nodes"].values():
    _, launcher = targets(node, revision)
    if launcher:
        node["launcher"] = launcher
backup = state / ("before-" + revision + ".json")
with backup.open("xb") as handle:
    handle.write(previous)
candidate = state / ("candidate-" + revision + ".json")
with candidate.open("x") as handle:
    json.dump(config, handle, indent=2)
    handle.flush()
    os.fsync(handle.fileno())
if path.read_bytes() != previous:
    raise SystemExit("configuration changed during rollout")
candidate.replace(path)
print(backup)
PY
dispatch rollout "$REV"
dispatch inspect
```

With neither mode flag the rollout command only reads worker state. It also checks
the configured execution worker launcher path. Require `verified` true, one successful
row per registry entry, identical Git trees, the intended revision and
the new explicit launcher on every execution worker. Save both returned evidence
paths. A missing or malformed reply fails the verification. Confirm live
worker probes, Linux scope checks and policy before re-enabling supervision.

The rollout audit verifies files and the desk's selected launcher. To
activate that release, set each worker's local `node.launcher` to the
same verified path and follow the [receiver restart checks](peers.md#run-the-worker-receiver).
From a peer, compare both `receiver_revision` and `launcher_revision`
in `tools/rally load` with the intended commit. A missing revision needs
local verification. Check that all intended workers respond and that a
test order's `status` shows its expected source, destination, settings
and scope. Verify direct orders independently of the automation desk.

## Rollback

Pause the desk and drain the cycle. Keep all releases, worker checkouts,
tasks, WAL, evidence and sessions. For a compatible previous dispatcher
release, select its already verified launcher paths using the saved private
config. Pair the previous receiver with its matching launcher on each
worker. For the standalone unit, use [CLI rollback](peers.md#install-and-upgrade).
For a managed unit, point its override directly at the verified saved
`~/.local/share/rally-tools/releases/<commit>/tools/request.py` using
the same Python arguments and replace `~` with `%h` in the unit. Restore
the canonical override on the next forward rollout. Repeat the restart
and revision checks. Recheck current authorizations and probes before resuming. Avoid
restoring retired submission routes or using a launcher that lacks local
admission. When worker protocol or schema compatibility is uncertain,
leave the service paused and roll forward through a reviewed corrective
commit. Never reset a worker checkout or delete a release to roll back.

## fh- to rally- rename soak

The confinement tooling was renamed from pre-Rally `fh-` names to
`rally-` names (launcher `rally-run`, cache `~/.cache/rally-sandbox`,
state `~/.local/state/rally-lanes`, `rally-lane-*`/`rally-tmux-*`
scopes, `RALLY_*` env). During the soak both generations work:

- Renamed releases ship `rally-run` plus an `fh-run` compatibility
  symlink; pre-rename releases ship only `fh-run`. Manifest, publish
  and installer rollback are generation-aware, so rollback across the
  rename works with the documented procedure.
- Identity checks accept both scope generations, so lanes launched
  before the rename stay verifiable; briefs name both env variables;
  `FH_*` variables are still set alongside `RALLY_*`.
- Legacy state/cache directories win while they exist: an existing
  `fh-lanes`/`fh-sandbox` keeps serving until moved, and creating the
  `rally-` directory early cannot split state. Do not symlink either
  directory; real-directory and `O_NOFOLLOW` checks reject symlinks.

Required flip order: (1) desk consumers accept both launcher names;
(2) merge and roll the renamed release to every worker (receiver
restart at cutover; live lanes keep their `fh-` scratch and scopes);
(3) only then point configured launchers and caller scripts at
`rally-run`. Never point a config at `rally-run` in a pre-rename
release, and never pair an old receiver with a renamed release's
launcher for new attempts.

Directory migration is optional during the soak and closes the
rollback window: pre-rename code reads only `fh-lanes`/`fh-sandbox`,
so after migrating, rolling back would start on fresh legacy
directories and orphan the migrated state — and rolling forward
again would legacy-win onto those fresh directories. Either defer
migration until rollback is no longer contemplated, or move the
directories back before any rollback. To migrate one worker: drain
its lanes (live lanes hold brief, grant and tool-home paths into
these directories), stop the receiver, move
`~/.local/state/fh-lanes` to `rally-lanes` and
`~/.cache/fh-sandbox` to `rally-sandbox`, then restart the receiver.
If a `rally-` target already exists non-empty, do not merge blindly:
state trees contain singletons (`vault.git`, admission records,
mailboxes) that cannot be merged by copying; reconcile manually or
leave the legacy directory serving. Retire the `fh-run` symlink, dual acceptance and `FH_*`
duplicates in a later release after at least a week with no `fh-`
scratch creation or `fh-run` launches (not before 2027-01-07).
