# Rally glossary

## Machines

| Term | Meaning |
| --- | --- |
| Peer | A device in the local roster. Every peer can send orders and inspect activity. |
| Initiator | The peer that sent a particular order. |
| Desk | A person, agent or app using the CLI on a peer to dispatch and track work. A fleet can have many desks. |
| Desk owner | The peer that can correct eligible tasks or cancel them. The sender starts as owner. |
| Initiator-only peer | A device that can send orders and inspect activity but has no receiver. |
| Worker | A peer that can also run tasks. One worker can run several agents at once. |
| Receiver | The local `rally serve` process that accepts and records a worker’s tasks. |
| Roster | The list of trusted devices and their roles, stored separately on each peer. |

## Work

| Term | Meaning |
| --- | --- |
| Order | One submission describing the work, settings and optional destination. |
| Request ID | The sender’s identifier for an order. Use `rally receipt` with this ID if delivery is uncertain. |
| Work ID | An optional identifier shared by desks before submission. It directs every retry to one worker and one accepted group. |
| Handoff | An offer and acceptance between two peers to change who manages a task group on its current worker. |
| Task | One independently tracked unit of execution with an ID committed by the worker. |
| Attempt | One try at starting and running a task. A retry keeps the task ID. |
| Swarm | Several independent tasks from one order on one worker. Each gets a separate ID and workspace. |
| Workflow | A label that groups related tasks, including tasks on different machines. It carries no scheduling rules. |
| Orchestrator | A person, agent or program that decides what to send next. It uses the ordinary peer interface. |
| Harness | The coding application the worker runs for a task. |
| Capability | A named requirement a worker declares and checks locally, such as an installed compiler. |
| Pool | The measured provider capacity available to a harness. Several workers can share a pool using explicit allocations. |
| Scope | The workspace access requested for a task, either a read-only review or an editable Git worktree. |

For example, an orchestrator can send one review to each of two workers
using the same workflow label. That gives it two request IDs and two task
IDs. It can use `rally list --workflow review --all` to see both tasks if
it used `--workflow review` on each order.

See the [commands](requests.md), [workflow examples](orchestration.md)
and [resource guide](resources.md).
