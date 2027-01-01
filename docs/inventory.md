# Fleet inventory

Open **Inventory** in the [dashboard](dashboard.md) to compare worker
capabilities, skills and MCP server registrations. **Changes** shows the
latest results reported by each worker. Inventory is optional. It has
no effect on who can send work. For a private CLI report, see
[fleet checks and receipt-owned updates](fleet-checks.md).

## Try the workflow

Run `rally dashboard --demo --port 0` and open the printed URL. From a
checkout, use `tools/rally` in place of `rally`. Demo changes stay in that
browser tab. **Reset demo** restores the sample data.

1. Choose **Capabilities**, **Skills** or **MCP servers**. Search by name
   and filter by machine, harness or state. Select a column heading to
   focus on one machine. Use **Available to install** or **Can uninstall**
   to see only items with that action for the selected targets.
2. Select an item or cell to see each observation, its timestamp and the
   actions that worker offers. Choose **Install**, **Update** or
   **Uninstall** to add a proposed change. **Undo** removes a selection.
3. Choose **Review changes**. Check the action, item, machine and harness
   on each line, then apply the selection. Leaving the review without
   applying sends nothing.
4. Inspect each result, then open **Changes**. The live dashboard refreshes
   the inventory after applying. For a harness registration, start a new
   session to check discovery. Existing sessions keep running.

## Enable a dashboard host

Each worker starts with inventory access off. In that worker’s private
`~/.local/state/rally/config.json`, add a top-level field alongside
`members` and `workers`. Preserve the other fields. This example trusts
the enrolled peer named `laptop-a` to host the dashboard.

```json
{
  "inventory_hosts": ["laptop-a"]
}
```

Use the peer that runs the dashboard, even if you open the page from
another device. An initiator-only peer can host it. Apply roster changes
when safe to restart the [receiver](peers.md#run-the-worker-receiver).
Use `[]` or omit the field to disable access. Terminal access uses an
independent setting.

**Trust the whole host.** The receiver authorizes the device for both
inspection and supported changes. Local processes on that device can
contact the receiver directly. Browser access adds these restrictions.

| Dashboard command | Inventory access |
| --- | --- |
| `rally dashboard --local` | Read-only on loopback. The dashboard host still needs worker access. |
| `rally dashboard` | The private HTTPS dashboard’s owning user can view inventory and apply offered actions. Use an untagged host with an identifiable user owner. |
| `rally dashboard --demo` | Simulated inventory and history. No worker connections. |

If a peer only needs to check a release, use
[`verify_hosts`](fleet-checks.md#grant-verification-only). That list
does not authorize inventory reads or changes. Direct dispatch requires
neither of these permissions.

## Interpret the observations

Discovery reads recent worker probes, a bounded set of executable names,
skill directories and local registries. It leaves registrations alone.
The dashboard receives names, states and selected metadata. Definitions,
environment values and credentials stay on the worker.

- **Detected** means an executable or skill file was found. **Registered**
  means a link or server entry was observed. Neither verifies that a
  harness can use it. Inventory does not start tools or sign in to servers.
- **Missing** requires evidence of absence. **Unknown** includes cells
  where the worker supplied no observation. **Partial** can mean different
  harnesses reported different states. Inspect the individual rows.
- A partial inventory warning leaves the other readings and offered
  actions available. Discovery is limited to 1,200 rows, with limits on
  scanned directories and registry size. **Unavailable** means the
  dashboard could not get an inventory from that worker. Check the
  connection, receiver version and `inventory_hosts`, then refresh.

## Stage optional changes on a worker

Most discovered items are observational. Entries maintained by
[registration repair](sync.md) remain under that policy. Workers also offer
the bundled Rally skill and unambiguous local skill sources from repair
declarations to other existing harness directories on the same machine.
No skill or configuration is copied between workers. Other changes
require a private catalog on each destination.
The browser cannot provide paths, commands, packages or server definitions.

Stage trusted sources under `~/.local/share/rally-library/`. Create
`~/.local/state/rally/inventory-catalog.json` as a regular file owned by the
receiver user with mode `0600`. It holds at most 512 entries and 256 KiB.
Use distinct combinations of kind, harness and name. Paths are relative to
the user’s home. Keep only entries for sources you have staged.

```json
[
  {
    "kind": "skill",
    "name": "sample-outline",
    "harness": "shared",
    "source": ".local/share/rally-library/skills/sample-outline/1.0",
    "version": "1.0"
  },
  {
    "kind": "capability",
    "name": "sample-format",
    "source": ".local/share/rally-library/tools/1.0/sample-format",
    "version": "1.0"
  }
]
```

The skill source is a directory containing a regular `SKILL.md`. This
example links it into `~/.agents/skills/`. The capability source is an
executable whose filename matches the entry name. It links into
`~/.local/bin/`. Make sure those destination directories already exist,
belong to the receiver user and have no group or other write access.
Use real directories throughout. An existing external command on
`PATH` prevents installing a competing link.

To offer an update, stage a new revision in a separate directory and
point the catalog entry there. Changing a version label alone leaves
the link unchanged. Uninstall removes the managed link and preserves
the staged files.

### MCP servers

Use a harness key and matching registry format from
[`MCP_ROOTS`](../tools/dispatcher/inventory_discovery.py). For a harness
with a JSON registry and the `mcpServers` table, a staged source at
`~/.local/share/rally-library/servers/sample-reader.json` can contain
the following definition for an existing local command.

```json
{
  "mcpServers": {
    "sample-reader": {"command": "sample-reader", "args": ["--stdio"]}
  }
}
```

From the checkout, print compatible catalog entries without modifying
any files. Add only the entry for the harness you intend to configure.

```sh
python3 -B -S - <<'PY'
import json
from tools.dispatcher.inventory_discovery import MCP_ROOTS

for harness, (path, table) in sorted(MCP_ROOTS.items()):
    if path.endswith(".json") and table == "mcpServers":
        print(json.dumps(dict(kind="mcp", harness=harness, name="sample-reader",
                              source=".local/share/rally-library/servers/sample-reader.json")))
PY
```

The source must contain only the expected server table. Use exactly one
of `command` or `url` for the selected enabled server. The source and
registry must use the same JSON or TOML format, each limited to 1 MiB.
Keep them private, with existing user-owned parent directories. JSON
formatting can change on save. TOML edits require a block Rally can
safely reproduce. Uninstall affects only the managed registration.

## Limits and recovery

- On macOS the only offered change is adding a missing skill link.
  Updating or removing links and changing executables or MCP registries
  are disabled.
- Rally checks ownership and the current registration again when applying.
  Existing external registrations and locally modified targets stay in
  place. Refresh and review again after a catalog edit or receiver restart.
- Each operation has its own request ID and result. The dashboard sends
  them one at a time. A later failure leaves earlier successful changes
  intact. If delivery is unconfirmed, check the target and **Changes**
  before attempting a new change. The browser never automatically replays
  an uncertain operation.
- Each receiver stores ownership and receipts in
  `~/.local/state/rally/inventory.sqlite`. **Changes** shows up to 50 recent
  results per responding worker. An empty view gives no information about
  unreachable machines or changes made outside Rally.
