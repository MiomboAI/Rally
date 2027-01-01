# Rally

Rally lets any machine in a private fleet send a coding task to a worker
and follow it from any peer. A direct order requires only the initiating
peer and the chosen worker. After acceptance, the worker can finish even
if the initiator disconnects.

## 1. Peers

Every enrolled peer has equal authority to issue orders and inspect fleet
activity. The only distinction is whether the machine can also receive work.

| Peer | Send tasks | View fleet load and task status | Receive and execute tasks |
| --- | --- | --- | --- |
| Initiator-only | Yes | Yes | No |
| Worker | Yes | Yes | Yes |

An initiator-only peer needs the CLI, a roster and outbound connectivity
to workers. It needs no listening port, coding harness, provider account
or running service. A worker runs a receiver and owns its local execution
state. Workers can send work to one another using the same CLI.

Bind the source and destination to enrolled device identities on the
private network. Derive the source from the connection. Each peer keeps
a local copy of the roster. Work needs no project catalog, preapproved
template, third-party permission or shared database.

A desk is a person, agent or app operating from a peer. Multiple desks
can work concurrently. The authority boundary is the enrolled device
and its project context. Agent names are display labels.

Rally governs work explicitly dispatched through it. Local development
remains independent on every machine.

Every peer ships the same [instruction guide](docs/instructions.md).
Harnesses and orchestrators may consume it directly or use the
[Rally skill](tools/skills/rally/SKILL.md). They retain control of their
own instructions. Rally never writes `~/AGENTS.md`. Integration checks
are optional diagnostics and cannot block dispatch.

## 2. Orders and placement

An order describes a task and its project context. It can specify a
worker, harness, model, effort, speed, session persistence, required
capabilities, resource budget, scope, private input and agent count.
A single task and a swarm use the same [submission interface](docs/requests.md).

- **Named worker.** Send the order straight to that worker. Other peers
  need not be reachable. If the named peer is initiator-only, return a
  clear error and identify the workers. Never queue work for it.
- **Open placement.** Query workers directly. Choose a compatible worker
  using current capabilities, project availability and load. An idle
  initiator-only peer contributes no execution capacity.
- **Settings.** Honor explicit settings. Otherwise choose the best current
  model for the selected harness and its maximum effort. Choose the model
  before comparing free capacity. A busy pool cannot justify a downgrade.
  Persistence means a saved, resumable session and is independent of effort
  and speed.

If the preferred pool cannot serve the order, try another compatible
pool or, while placement is open, another worker. If none can serve it,
show the blocker, where the order is held and how it will be retried.
Never silently discard, substitute or weaken an order.

## 3. Acceptance and recovery

The initiator saves the request ID, order and selected destination before
delivery. The worker commits the source identity, request ID and all task
IDs together in local durable storage. Return a distinct task ID for each
agent immediately after commit. Acceptance and verified execution are
separate events.

Reusing a source and request ID with identical arguments recovers the same
IDs. Reject a conflicting reuse. If a reply is lost, retry the same key at
the original device. Never redirect a possibly accepted order or generate
a second order to discover the first one's status.

An optional shared work ID binds the selected worker and its enrolled
device before the first submission. The worker serializes acceptance
across senders, preserving each local retry key. An identical order
may carry a different orchestrator label. A match returns the original
task group. A conflict never starts work. A lookup by work ID returns
only public group metadata. A different ID always denotes distinct work.

Only a confirmed, automatically placed group can change workers before
any reservation. The sender must pin one successor. The worker must
atomically remove the entire group from scheduling and retain the release.
The successor verifies that decision, the IDs and the unchanged order with
the previous owner before accepting. Preserve the original request and
task IDs across retries. A named target, shared work ID, handoff offer,
saved workspace, amendment or earlier attempt closes this option.

The current desk owner in the original project context can correct an
eligible queued task before launch or cancel an individual task.
Preserve the original submission, record each correction separately and
serialize corrections with reservation and release. A placement preview
discloses no brief or private input and creates no order.

The original peer starts as desk owner. The worker can transfer management
of a group only by an explicit offer from its current owner and timely
acceptance from the named peer. Bind both devices, check the project
context and serialize resolution with cancellation and release. Keep the
original source and private access intact. Reject stale ownership revisions,
old withdrawals and conflicting or expired offers. Never signal a session
or move a task during a handoff.

A worker records each attempt before launch, claims it once and reconciles
unfinished attempts on restart. A missing response alone cannot establish
that an attempt never ran. Only the current attempt may publish a result.
A task accepts at most one successful result. A saved session resumes on
its original worker.

## 4. Execution

The destination owns admission, isolation, launch and observation. These
checks run locally as part of executing an accepted order.

1. Check current harness and provider evidence, including authentication,
   access to the requested model, quota and required capabilities. Upgrade
   a stale harness and verify it again before launch. If an upgrade cannot
   run, surface the reason and keep the order intact.
2. Account for occupied sessions and reservations, load, memory, worker
   slots and pool capacity. Prevent overlapping reservations for a
   workspace. Shared provider limits must hold through network partitions.
3. Record the origin, task, attempt, destination, selected pool, scope,
   limits and exact launch settings. Launch the interactive harness
   through the worker's confined launcher. Each agent gets a separate
   workspace, session and result.
4. Keep private inputs read-only. For reviews, deny project writes and
   collect the result in a private return directory. For edits, restrict
   project writes to the assigned linked worktree. Preserve existing
   work and unrelated sessions.
5. Verify confinement, resource limits, harness version and effective
   settings against observed execution evidence. For persistence,
   require a matching saved session. Flag missing or contradictory
   evidence and withhold success. Keep resources reserved until verified
   exit.

## 5. Fleet visibility

Any peer can query workers directly. Each worker is authoritative for
its own tasks. Fleet views must identify incomplete coverage.

| Query | Required information |
| --- | --- |
| Load | All peers and their roles, worker capacity, occupancy, queue depth and blockers |
| List | Task IDs, origin, desk owner, destination, project, state and progress across workers |
| Work | All task IDs, states, activity when available, source, desk owner and latest handoff for a shared order |
| Inbox | Origin-scoped index of questions, publications, quiet-session warnings and outcomes, with coverage gaps |
| Verify | Registered release, worker checks and explicit coverage of the selected target, workers or full roster |
| Status | One task's attempts, requested settings, execution evidence, blockers and retry progress |
| Receipt | The initiating peer's saved order outcome or same-key recovery |
| Result | Verified private output for the originating machine and project context |

Distinguish an initiator-only peer from an unreachable worker. Distinguish
idle, busy, full and unknown capacity. Label cached observations with
their age or timestamp. Never use stale observations as available slots.

Optional [agent, workflow and parent labels](docs/orchestration.md) are
shared metadata. They grant no authority and introduce no additional role.

Keep credentials on their home machine. Exclude task briefs, input files,
private outputs and resume identifiers from shared status. Keep operational
state and evidence in private storage.

Report session activity separately from durable state. Only the verified
current attempt can publish an activity observation. Expose the existence
of a question or result without its contents. Keep private retrieval with
the submitting peer and project context after any transfer of management.
Reading an inbox must never advance an order or retry delivery.

A quiet session can be busy. Expire observations, identify their source
and never infer exit or free capacity from silence. Distinguish an
immediate load, memory or session refusal from advisory pressure over
successive worker probes. No history or inbox entry authorizes a launch.

Verification-only peers may request release evidence without gaining
inventory administration or terminal access. A worker-only check makes
no claim about sender pins. A sender-only peer checks its own installed
CLI. Keep managed sender installations on protected physical paths
without weakening the pin checks for shared homes.

### Optional task terminals

The [dashboard](docs/dashboard.md) can expose the terminal of a verified
Rally task running on Linux or macOS separately from shared status.
Terminal access defaults to off. Each worker selects trusted dashboard
hosts by enrolled device identity. Every process on such a host can call
the worker’s terminal action. This permission is independent of ordinary
task submission.

For live browser access, require private Tailscale Serve HTTPS and a
viewer login matching the dashboard host owner. Serve only metadata over
local HTTP. Bind output and input to the selected task, worker and
generation. Reject an unverified or changed attempt. Never start a new
harness, switch to another session or replay uncertain input. Closing the
terminal leaves the task running.

On macOS, require a native launch receipt and the private tmux socket
created for that attempt. Never contact the default server or a personal
session. Reject attempts without this evidence.

## 6. Acceptance checks

- From a CLI-only peer, submit a single task and a swarm to a worker.
  Confirm all IDs and verify that the worker continues after the source
  disconnects. Repeat with a worker as the initiator.
- From another peer, inspect load, list and status. Verify that queries
  skip initiator-only peers and distinguish an unreachable worker from
  an idle one.
- Check that a full worker explains the delay, an incompatible pool cannot
  lower the model, and a stale harness cannot run the task.
- Drop an acceptance reply, retry with the original key and confirm that
  the worker created no additional tasks. Check restart recovery.
- Submit the same shared work ID concurrently from separate peers. Verify
  one group, then race acceptance against revocation of a handoff. Verify
  one owner and unchanged private access.
- Compare the requested settings, scope and resource limits with observed
  execution. Confirm that a different peer can see progress while only
  the originating context can retrieve private results.
