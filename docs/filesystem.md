# Worker filesystem policy

The optional automation desk can inspect worker filesystems. Run these
commands from the desk checkout to get fresh worker observations. They
leave files, registrations and sessions in place.

```sh
python3 -I tools/dispatch.py --config dispatcher.json hygiene --summary
python3 -I tools/dispatch.py --config dispatcher.json hygiene
```

The first command prints one row per configured node. The second prints
private JSON with names, paths and individual errors. Both exit nonzero
if a worker needs attention, evidence is incomplete or no nodes are defined.

| Status | Meaning | Next step |
| --- | --- | --- |
| `pass` | Complete inventory with no filesystem findings | Keep monitoring |
| `review` | Inventory found misplaced work or a registration problem | Inspect the named entries and identify the producer |
| `partial` | Some evidence is incomplete | Investigate errors before relying on the counts |
| `unknown` | No usable worker response | Verify identity, route, revision and clock |

A dash means the count could not be established. **Skills** counts
undeclared hidden directories containing only a `skills/` directory.
**Misplaced** counts clones at the project root. **Review** counts
missing or prunable linked worktrees and those with a missing or invalid
Git marker. **Absent** counts distinct active desk task targets missing from their
project's linked worktree records. **Errors** includes failed session
and cache probes. On macOS the report skips the cache walk and marks
all sessions as protected.

## Plan a project migration

On the desk, save the plan in private state. Each run takes a new
inventory. A nonzero exit reports drift or incomplete evidence.

```sh
python3 -I tools/dispatch.py --config dispatcher.json hygiene --plan
```

The plan groups misplaced clones and worktree records by project.
It includes missing active desk task targets, affected target paths, queued,
running, held and draining work, and locked registrations. An offline
worker has unknown coverage. A partial inventory preserves what was
observed. The planner returns a protected summary for macOS workers.
It offers migration suggestions only for Linux. Inventory and planning
are read-only on every platform.

For a misplaced Linux clone the planner reads its local origin setting
without contacting the remote. It suggests a repository-named child
only for recognizable Git URLs and an unoccupied path. The suggestion
is relative to `~/projects`. The report omits URLs and task briefs.
An absent destination, a lock, a linked worktree or a task dependency
needs operator review. The command has no apply mode.

The desk plan only knows reservations in its own store. Cross-check
`tools/rally list` and each destination's private state before moving files.

1. Select one project. Check all listed dependencies, external scripts,
   active processes and independently opened workspaces. Verify the
   repository name, mounts and destination again. A clear plan cannot
   authorize a move.
2. Hold new placements for that project. Preserve uncommitted files,
   private refs, unpushed commits and linked checkout metadata. Follow
   the site's migration process and prepare a verified rollback.
3. During the approved window, migrate the primary clone and update
   references together. Keep workshop files and linked worktrees as
   siblings of the clone. Verify every linked checkout against its
   primary and check all branch heads before resuming.
4. Rerun the plan and conformance. Review missing records against the
   quarantine manifest before deciding their disposition. Never prune
   from the report or clear findings with broader write grants.

## Declare exceptions once

Use the reviewed inventory to populate the node's `filesystem` object
in the private desk configuration. An omitted object defaults to no
exceptions. For example, a worker with a native SDK and one externally
stored project might use this configuration.

```json
{
  "filesystem": {
    "native": ["Sample SDK", ".example-editor"],
    "mounts": {"sample": "/vol/work/projects/sample"},
    "links": {"sample/preserved": "/vol/work/projects/sample/preserved"}
  }
}
```

- The home check reserves `AGENTS.md`, `capabilities` and `projects`.
  Add exact names for native or protected locations. Wildcards, paths
  and duplicate names are invalid. Names in instruction prose confer
  no authority. Native exceptions only affect reporting.
- The probe lists top-level entries and checks for skill-only directories
  using names and file types. It leaves other hidden tool state alone.
  A skills-only finding calls for checking which tools still need the
  registrations. Do not remove links based on this signal.
- A mount key is relative to `~/projects`. Bind a whole project, or
  bind individual clone and `worktrees` directories within that project.
  For example, `sample/repo` can point to `/vol/work/projects/sample/repo`.
  Each destination must be an absolute physical directory outside the
  worker home. Its suffix must match `projects/<key>` and the link must
  point directly to that exact destination. Parent and child declarations
  cannot overlap.
- Treat each binding as a potential **write grant** for the corresponding
  project. Verify ownership, purpose, contents and storage boundaries
  before approval. Never add a mount to silence a report. Shared data,
  backups and preserved work do not belong in these grants.
- A `links` entry declares one exact symlink under `~/projects`
  (preserved or shared storage, an instruction link) for inventory
  verification only. It confers no write grant and never makes a
  workspace admissible. The link must match the declared target
  exactly or hygiene reports it. Never declare a link to silence a
  report without reviewing its destination.
- Keep task targets in their logical form under
  `~/projects/<project>/worktrees/<name>`. The worker checks the
  declaration before the launch claim, at preparation, during consumption
  and at sandbox entry. The launcher uses the verified physical directory.
  The same policy applies to checkpoint transfer and proof reads.

## Diagnose drift

Every normal probe checks home names. The desk records open findings in
`latest.json` under `home_findings.<node>.since`, with the first desk
observation time in Unix seconds. An unreachable worker retains its prior
findings with `current` set to false. The next complete observation
reconciles them. A `home_history_error` indicates the previous monitoring
snapshot could not be read. Observation times do not prove authorship.

Daily hygiene and [conformance](conformance.md) also examine Git metadata
at each project root and one level below it. The scan includes misplaced
clones and flags unknown links or unexpected Git markers. It preserves
successful results from other directories when a Git command fails.
Deeper repositories are outside this layout. Regular scheduling probes
avoid the full Git scan.

For each new finding, check the producer's working directory, temporary
path and output arguments. Fix the source and repeat the same operation.
Confirm the next inventory contains no new entries. Keep existing work
in place during review. There is no automatic pruning. A filesystem
finding fails the audit. Only an invalid workspace or missing launch
authority blocks that placement.

## Roll out together

Review mount declarations before the [code rollout](rollout.md). Upgrade
the desk, worker and pinned launcher together. Older workers cannot attest
to the new layout checks. Recheck conformance and compare repository and
worktree counts with independent Git listings. Later declaration edits
hot-reload. Verify the reload in `latest.json` and rerun hygiene.

The dispatcher starts short-lived transport and recorder helpers in a
private directory under `/tmp`. The worker CLI does the same before
running an operation. Each sets `PWD`, `TMPDIR`, `TMP` and `TEMP` and
uses a private umask. Use absolute executable and input paths in helper
vectors, or find the executable on PATH. Use explicit approved paths for
durable outputs. Empty scratch directories are released on exit.
Unexpected files stay in private scratch for review.

These defaults prevent accidental relative writes. Only launched lanes
and their descendants receive the launch sandbox. Independent shells,
file transfers and services still need an explicit working directory and
output paths. Correlate new findings with their own execution records.
