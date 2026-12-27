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
Every job with a harness
implicitly requires its executable. The desk accepts worker probes and
registration reports up to 120 seconds ahead of its clock to allow for
clock skew. Missing evidence, larger offsets and observations older than
the configured TTL block admission. Provider meters and the watchdog
heartbeat use the observing host's clock and reject future timestamps.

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
- Repeat the declaration per harness. Omit `sync` or use an empty map
  on machines outside registration management. Once a node has a
  nonempty map, a job must have a matching, current and clean view.
  The worker identity must match the node key or its `worker_name`.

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

The automatic action for MCP is limited to an absent registry file.
Conflicting targets, unknown sources, unexpected registrations and
changes to existing shared registries require review. A harness with
these issues is held for manual resolution. No repair ever overwrites,
prunes or installs software. Check `latest.json` under `samples` and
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
