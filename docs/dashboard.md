# Rally dashboard

Follow worker load, tasks and workflows in a browser. On trusted hosts,
the dashboard can also show and steer Rally tasks running on Linux
or macOS. An initiator-only peer can host the dashboard and send tasks.

## Private HTTPS on the tailnet

Run this command on any [configured peer](peers.md).

```sh
tools/rally dashboard
```

Open the printed HTTPS URL from a device that can reach this host over
the tailnet. The local HTTP server binds only to IPv4 loopback. Rally
starts [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)
in the foreground for that server. Tailnet access rules determine who can
view the page, including devices outside the Rally roster. Rally never
configures public Funnel access.

Rally picks the first free Serve port among 443, 8443 and 9443.
Use `--https-port NUMBER` to choose a different one. Existing routes
remain untouched. Ctrl+C closes the dashboard and its temporary route.
The Tailscale daemon must be online with a DNS name and HTTPS enabled.
For a live terminal, the viewer’s Tailscale login must match the Tailscale
account that owns the dashboard host. Other viewers with page access
can still inspect shared fleet metadata. Tagged hosts and hosts without
an identifiable user owner only offer metadata. For a terminal, run the
dashboard on an untagged device owned by your Tailscale account, add
that device to the worker’s `terminal_hosts`, and open its private URL.

## Send a task from the dashboard

Browser submission is off by default. To enable it for this run, start
the dashboard on a trusted, enrolled machine you own.

```sh
rally dashboard --allow-submit
```

Open the printed private HTTPS address with the Tailscale login that
owns the host. Only that login can preview and send work. Other viewers
keep their usual access. The option is unavailable with `--local` and
`--demo`. It grants no terminal or inventory permissions.
Use a host where you trust every local user and process. The worker sees
the enrolled host as the sender, just as it does for CLI orders.

1. Choose **New task**. Enter the project name and, if it has several
   checkouts, the repository name. Leave the agent and worker on
   **Automatic** or choose one explicitly.
2. Keep **Read only** for a Linux review. Choose **Allow edits** for a
   fresh worktree on Linux or macOS. Enter the task in your browser.
3. Choose **Preview placement**. Rally checks current worker reports
   without sending the task text, reserving capacity or creating an
   order. If no worker is ready, open **Worker checks** and try again
   after resolving the blockers.
4. Check the proposed placement, then choose **Send task** within five
   minutes. This submits one real task using the worker’s provider
   account. Automatic placement checks again and can choose a different
   machine. A named worker stays fixed. If capacity changes, a task can
   still queue. Choose **View task** to follow it.

The dashboard host sends the order and keeps the private outbox. Save
the request ID. If delivery is pending or the reply is lost, use **View
receipt** and run `rally receipt REQUEST_ID` on that host to recover or
retry the same order. Sending a new task creates a separate order.
When available, tab storage keeps only the sending machine and request ID
during recovery, never the brief. Use the [CLI](requests.md) on the
dashboard host to collect private results or send files and task groups.

## Local browser and demo

```sh
tools/rally dashboard --local --port 8765 --interval 10
tools/rally dashboard --demo
```

Use `--local` for live metadata only on the same machine. Live data still
requires the peer network. The loopback port defaults to 8765. Pass
`--port 0` for a free port. The refresh interval defaults to ten seconds.

Use `--demo` to try the controls with synthetic tasks and a simulated
terminal. It needs no roster and sends no keys to real workers.

## Inventory and changes

Open **Inventory** to compare capabilities, skills and MCP server
registrations. **Changes** lists recent results from responding workers.
Try both in the demo. Live access requires a separate `inventory_hosts`
entry on each worker. See [Fleet inventory](inventory.md) for read-only
access, private catalogs and how to review a change before applying it.

## Link to a task or inventory view

Append one of these fragments to the root URL of your private HTTPS
dashboard. Only use a dashboard you trust. Keep links with task IDs private.

| Fragment | Destination |
| --- | --- |
| `#activity` | Active tasks with filters cleared |
| `#terminal/TASK_ID` | The selected task and its terminal availability |
| `#inventory/skills` | Skills across the fleet |
| `#inventory/mcp` | MCP server registrations across the fleet |

Replace `TASK_ID` with the full 32-character lowercase hexadecimal task ID.
Rally checks the current worker and attempt. Confirm the project and
worker, then choose **Open terminal** to attach. On a phone, tap the
terminal to show the keyboard. Closing the terminal detaches the viewer
and leaves the task running. Completed tasks show their details only.

Opening a link never sends input, submits work or applies inventory
changes. The same dashboard owner and worker permissions still apply.
The fragment stays in the browser. A task lookup sends only the ID to
the dashboard, which checks the workers.

## Follow activity

- The active view shows workers as they respond. **Checking** means a
  worker has yet to report. During a refresh, **Last seen** marks its
  previous load or tasks. Select a row for the timestamp. Recent readings
  stay visible for up to two refresh intervals plus one second. They
  cannot enable a terminal and are excluded from live counts.
- Expand **Partial data** to see pending and failed updates separately.
  Load and task lists refresh independently. Summary counts show how
  many workers reported. **Occupied slots** includes blocked workers
  with a current reading. The free count excludes blocked workers.
  Check memory and provider capacity before placing a new task.
- **Pause** stops automatic refreshes. A refresh in progress or one you
  request manually still checks for outstanding replies every second.
- Check worker occupancy and queue depth before sending new work. Initiator-only
  peers have no execution slots. Occupancy can include other observed
  sessions, while the task table covers Rally orders only. An unreachable
  worker may still be running jobs. Its last known load appears in
  machine details and never counts toward current capacity.
- Follow active tasks and inspect the next retry time in task details.
- Open a task to see **Sent from**, **Desk owner** and the latest handoff.
  Search by work ID or peer name. Use the [peer CLI](orchestration.md#hand-off-management)
  to offer, accept or revoke a handoff. Dashboard access does not grant
  management of an order.
  Select **All** to include completed tasks, then **Load older** to fetch
  earlier batches. Automatic refresh polls active work only. Use
  `tools/rally status "$task_id"` for detailed execution evidence.
- Select a workflow to see related tasks across workers. Filter by
  orchestrator or parent task to follow a single delegation. A task's
  details link back to its parent, including completed parents in history.
  See [agent workflows](orchestration.md) for the CLI equivalents.
- The shared views exclude private briefs, input files, review returns
  and saved-session identifiers. A live terminal can show private text
  printed by the harness. Keep its contents and any copies private.

### Find a question, result or quiet session

Use the activity buttons above the task table. Select one again to
clear it. **Running tasks** still includes sessions with an open question
or a published review. **All** adds the history loaded so far.

- **Waiting for input** points to an unanswered coding question. Open
  the task and use `rally inbox --human` on the original sending peer.
- **Result ready** identifies a published review or set of changes.
  The copy button gives you the command to run on the original sender.
  The dashboard never loads the private answer or artifact into the table.
- **Recent activity** means the worker saw terminal activity or measured
  workload CPU. **Idle** starts after five quiet minutes. **Possibly
  stalled** appears after an hour. Open the task to see the time and type
  of the last signal. A quiet task still owns its slot.

[Activity readings](requests.md#read-session-activity) have a short
lifetime. An offline worker cannot produce a new warning. A terminal
still requires its own current identity and access checks.

## Diagnose a queued task

Open **Tasks** and filter by **Queued** to see every queued task.
**Waiting** covers routine retries. **Checking** means Rally needs fresh
evidence. **Needs attention** highlights tasks needing human action and
failures. Select a task to see who can help, the next step, the worker's
reasons, check times when available, and the memory budget.
Corrected or moved tasks also show the correction
count or previous worker when reported. To change a queued task, use
the [CLI](requests.md#correct-a-queued-task) on its sending machine.

Open **Machines** and select that worker.

- **Host checks** separates activity from load, session and memory limits.
  Even an idle worker may be blocked. Each order still needs its own
  checkout, provider and resource checks.
- Check **Awaiting exit** for reservations held after cancellation or
  completion. This count is included in **Reserved**. For example, if
  a worker has 8 slots reserved and 3 awaiting exit, the other 5 are
  starting or running. A provider can be full even when the machine
  still has spare RAM. See the matching subscription for its own counts.
- Compare **Sessions** with the host limit and the one-minute **Load**
  with its own limit. CPU busy time is a separate percentage. Workers
  that track stall time also report how often tasks waited for CPU,
  memory or I/O over the last minute.
- Check **RAM available**, **Swap used** and **Spare RAM**. Spare RAM
  accounts for the system reserve and memory granted since the probe.
  Compare it with the task budget and any per-task limit.
- Each subscription shows the percentage left in its most constrained
  window, when that window resets and when the reading expires.
  **5-hour remaining** and **Weekly remaining** show the separate
  allowances when the provider identifies those windows. **Lowest
  remaining** can be zero even with weekly quota left. All windows
  must allow work. An unused window can have no reset time yet. Times
  use the browser’s time zone. **Stale** marks expired readings. A dash
  or **Unreported** means the worker did not supply a current value.
  Local slot limits describe host capacity. Provider slots appear only
  when the worker reports a provider limit. A registration advisory
  alone does not block a task. An **Other Pi pool** warning refers to
  a different provider on that machine. Check the requested model's
  own availability in its subscription details.

**Resource diagnostics** explains each observed host limit, including
load against its ceiling, occupied slots and remaining memory. A signal
seen across three spaced probes gets a separate note. CPU utilization
and stall percentages are advisory. Use [worker capacity](resources.md#read-a-workers-capacity)
to check a budget against the current measurements.

**Resource history** uses fresh worker probes from active dashboard
refreshes. The dashboard server keeps the latest 120 distinct samples
per worker for up to an hour in memory. Tabs share them until the server
restarts. Long pauses leave gaps in the charts. An offline worker’s
charts show the last observation and its timestamp. The dashed line
marks the worker’s load limit.

## Choose trusted dashboard hosts

Live terminals are off by default. To allow a dashboard on `laptop-a`,
add this entry to the private Rally configuration on each Linux or
macOS worker that should accept connections from it.

```json
{
  "terminal_hosts": ["laptop-a"]
}
```

Use the enrolled machine name from `members` for the host running
`tools/rally dashboard`. The browser can be on a different device.
Apply the change to the [Linux receiver](peers.md#run-the-worker-receiver)
or [Mac worker](native-macos.md#task-terminals) when it is safe to restart.
Omit the field or set it to `[]` to disable terminal access.

**Trust the entire dashboard host.** The worker authorizes the peer
device. Every process on a listed host can use the terminal action
directly, even when the dashboard is closed. The browser login check
applies only to requests through the dashboard. Only list hosts where
all users and processes can be trusted to see output and send input to
the worker’s eligible tasks. This setting has no effect on who can
submit work or view shared status.

## Interact with a running task

If a verified running task has no terminal icon, open its details.
The dashboard explains whether to use the private HTTPS URL, check the
viewer’s Tailscale account or check worker support.

1. Click the terminal icon in a running task’s row, or select the task
   and choose **Open terminal**. The header shows the harness, worker,
   project, task ID and attempt.
2. Type directly into the terminal. Use the arrow keys, shortcuts, paste
   and scrollback as in a local terminal. Ctrl+C copies a selection or
   sends an interrupt when nothing is selected. Touch devices show an
   extra row of keys. **Expand terminal** fits the browser window.
3. Drag to select text. Use the copy button to copy the selection, or
   the visible screen when nothing is selected. **Jump to live** returns
   to the current prompt.
4. Close the terminal to detach. If disconnected, choose **Reconnect**
   and check the screen before sending more input. The task continues
   independently. Rally never retries uncertain input.

The browser runs a locally bundled Ghostty WebAssembly terminal. One
private WebSocket carries the pane’s output, keystrokes and size changes.
The dashboard keeps a single connection to the selected worker, which
attaches a tmux control client to the existing session. A snapshot loads
the initial screen and up to 120 recent history lines. New output streams
as terminal bytes. Window changes request a new client size and the
terminal follows the actual pane dimensions, which other attached clients
can constrain. A resize can also change the layout seen by those clients.

The pane receives input directly, including control characters. The
browser cannot issue tmux commands, select a different pane or open an
unrelated shell. Terminal traffic stays outside shared status, logs,
receipts and the task outbox. Both peers need streaming support. Update
the receiving worker before updating the dashboard.

A terminal only connects to the selected running attempt. On a
[Mac](native-macos.md#task-terminals), the worker must advertise
`terminal_stream` and verify the private tmux session it created for
that attempt. Personal sessions and completed tasks are unavailable.
Use [the CLI](requests.md) to start a new task or recover a receipt.

## Browser assets

The dashboard serves the [Rally marks](https://miombo.com/brand/) and
[Ghostty Web](https://www.npmjs.com/package/ghostty-web) from the local release.
No CDN, package manager or build step is needed at runtime.
`python3 -I -S tools/vendor_ghostty.py` reproduces the JS, parser and MIT
notice from a digest-pinned npm archive. The browser build disables
automatic link navigation and parser logging and releases document
listeners on detach. The parser is stored as text for repository review
and served as WebAssembly.
