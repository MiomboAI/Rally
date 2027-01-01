# Capability probes and registration repair

Keep declarations in each [execution host's](peers.md) private node
configuration. If using an automation desk, mirror them for its probes.
Each destination manages its registrations with local source files and harness
directories. No registry contents or credentials travel between machines.
Here is a sample declaration inside a node.

```json
{
  "capabilities": {"example": "example", "build": "make"},
  "sync": {
    "example": {
      "skills": {
        "directory": ".example/skills",
        "entries": {"demo": "library/skills/demo"}
      },
      "mcp": {
        "registry": ".example/settings.json",
        "table": "mcpServers",
        "source": "library/registries/example.json",
        "names": ["demo"]
      }
    }
  }
}
```

Use the actual harness ID and its exact executable basename from the
adapter. Use `--requires build` for an order that needs the extra
executable. The worker checks discovery and execute permission in its
current PATH. The version probe also runs harness version commands.
Every job with a harness requires its executable.

## Choosing what blocks admission

By default `node.sync` enables discovery and repair. Missing skills,
registration conflicts and stale or missing views show up as warnings
in the worker's pool report. A coding job can still use an available
pool. The public warning omits local paths, skill names and server names.

For a harness that needs particular registrations for every job, add
this field alongside `sync` in the same node.

```json
{
  "required_registrations": {"example": ["skill/demo", "server/demo"]}
}
```

Use `skill/<name>` for a single root, `skill/0/<name>` for the first
of multiple roots, and `server/<name>` for an MCP entry. The name must
match its declaration. A missing registry affects every required server
in that registry. For a harness that must have a completely clean view,
use `["*"]` as its list. Repeat the policy on any desk admitting work.

Required registrations need a fresh report matching the current
declaration. Unknown requirements or incomplete discovery hold the job.
The desk allows up to 120 seconds of forward clock skew on worker
probes and registration reports. Missing evidence, larger offsets and
observations older than the configured TTL block admission for required
checks. Provider meters and the watchdog heartbeat use the observing
host's clock and reject future timestamps.

## Worker files

- Use normalized paths relative to the worker home. Keep source files
  and destination parents under that home, free of symlinks, and
  writable only by trusted administrators or the worker owner.
- Each entry under the existing `skills` directory must resolve to its
  declared source directory containing a regular `SKILL.md`. Point a
  built-in entry at its own directory. To include nested built-ins
  use entry names such as `.system/demo`. Declare existing regular
  metadata files in the optional list `"metadata": [".system/.marker"]`.
  Unexpected entries trigger review. For multiple discovery roots,
  supply `skills` as an array of these directory objects. Any harnesses
  sharing a root must agree on its declaration.
- The MCP source is a dedicated, locally reviewed registry containing
  exactly the named servers under a single top-level table. For the
  example above the source could contain
  `{"mcpServers":{"demo":{"command":"example-server"}}}`.
  Use a `.json` or `.toml` file matching the target format. TOML requires
  Python 3.11 or newer on that worker. Server names are registry keys, not
  paths: display names with spaces, punctuation or non-ASCII letters are
  accepted, while slashes, backslashes, control or invisible characters,
  leading or trailing whitespace and names over 128 characters are
  rejected. Harness IDs, table names and skill entries stay strict slugs.
  Declare `"names": []` and omit `source` for an empty table. Existing native files may contain other
  top-level settings. The worker compares server definitions locally,
  including additions, removals and changes. It neither starts servers
  nor tests their network connections.
- Repeat the declaration per managed harness. Omit both `sync` and
  `required_registrations` on machines outside registration management.
  The worker identity must match the node key or its `worker_name`.

## Bundled Rally skill

At receiver startup, a `rally` skill declared under
`.local/share/rally-tools/releases/<commit>/tools/skills/rally` follows
the published release selected by `node.launcher`. The receiver uses
this path in memory and leaves the private configuration file intact.
Other skill sources keep their declared paths.

On Linux the receiver can also advance an existing bundled link when
its [inventory receipt](inventory.md) still matches that exact link and
both releases pass local path and ownership checks. A repaired missing
bundled link receives a receipt for future upgrades. The CLI installer
also checks for links it manages in standard discovery directories when
`--upgrade` or `--rollback` switches releases. It reports the number
changed in `updated_skills`. Use `--dry-run` to verify a release without
changing any links.

An unowned, broken or locally changed link stays in place for review.
An explicit private catalog entry for the same skill and destination
also prevents automatic replacement.
For a verified Linux link that predates ownership receipts, the worker
owner can [preview adoption](fleet-checks.md#existing-rally-skill-links).
On macOS existing registrations stay untouched. The
[native worker](native-macos.md) still checks its isolated runtime view.

## Operation and verification

```sh
python3 -I tools/dispatch.py --config dispatcher.json probe
python3 -I tools/dispatch.py --config dispatcher.json repairs
python3 -I tools/dispatcher/sync_proof.py
```

The first two commands read the desk's registration observations and repair
history. For active peer service state, check the destination's private
`latest.json`. Each serving peer compares discovery to its declaration
during its cycle. A missing registration can queue a maintenance task
in the same local SQLite database as the lane queue. Maintenance needs
no provider reservation. The worker rechecks the
authorized additions and creates only missing symlinks to existing
sources. A separate read verifies the result. An interrupted response
leaves the repair open until fresh discovery can reconcile it.
If verification returns without confirming the change, Rally waits
60 seconds before retrying the same additions. Discovery continues
each cycle. A changed declaration or different set of missing links
can proceed immediately. The private repair report includes `retry_at`
while waiting. Run `rally doctor --live` to distinguish optional drift
from a required registration that blocks new work.

The automatic action for MCP is limited to an absent registry file.
Conflicting targets, unknown sources, unexpected registrations and
changes to existing shared registries require review. These issues pause
automatic additions for that harness. The maintenance queue only adds
missing links. Check `latest.json` under `samples` and
`repairs` for current issues and the corresponding local store for task history.
On macOS the dispatcher checks for both `session_policy` set to
`protect-all` and `registration_policy` set to `add-missing` before
repair. Older workers remain eligible for observation. Registration
repair creates only missing links at declared destinations. It leaves
conflicting or broken links in place for review.

The hygiene report marks every macOS session as protected, regardless
of age. Its tmux inventory covers only the sessions it can observe.
Registration repair never sends terminal input or removes files.
[Interactive terminals](dashboard.md#choose-trusted-dashboard-hosts)
require separate configuration and can attach only to a verified Rally
task on its private tmux server.

The daily `hygiene.json` reports Linux cache usage, session identity and
[home and worktree inventories](filesystem.md). Missing or prunable worktrees are flagged for review.

The standalone proof uses two disposable harness views and a temporary
worker home. It injects four missing registrations, runs the dispatcher
cycle, independently checks the four links and verifies that an
unexpected entry survives a second cycle without a second repair.
