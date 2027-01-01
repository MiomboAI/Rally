# Offline evaluations

Run from the repository checkout with Python 3.11 or newer on Linux.
The runner uses the standard library, disposable directories and synthetic
observations. It needs no desk configuration, network or provider access.

```sh
python3 -I -S tools/evaluate.py
```

The command prints JSON and exits successfully only when every scenario
passes. Each scenario contributes one point. The top-level `passed` and
`total` give the score. Under `scenarios`, each name has a pass flag and
its evidence or failure. The nested `conformance.evidence` includes its
own check count and full per-subject report. Failures leave independent
scenarios running so one defect cannot hide the remaining checks.

| Scenario | Evidence |
| --- | --- |
| Conformance | Enabled desk lock, completed cycle, SQLite store, one worker and one advisory node with local probe replies |
| Intake | JSON order accepted, raw launcher commands, chained shell commands and invalid effort or speed settings refused |
| Admission | Current meter accepted and stale, capped, unauthenticated and mismatched observations excluded |
| Handoff | One recorded send through the guard, missing scope evidence refused, one synthetic completion accepted |
| Cancellation | Reservations held through cancellation, late result refused, capacity reusable after exit |
| Hygiene | Session identity and age boundaries, plus three misplaced home entries detected and preserved |
| Registrations | Repair of missing links on two harnesses and preservation of conflicting content |
| Restart | Crash of the disposable dispatcher child and recovery without repeating its interrupted send |
| Rollback | Compatible read of a paused database, then reconciliation of the pending attempt after restart |
| Private plan | Two separate coding orders, replay with the original keys and a dependent review blocked after cancellation |
| Quota windows | Separate weekly and limiting percentages, expired observations hidden and ambiguous weeks omitted |
| Desks | Two peers get the same task, ownership passes on acceptance and the first sender loses cancellation rights |
| Sender inbox | Private review visible during execution, archivable by its sender after exit, with shared views free of content and coverage gaps explicit |
| Resource signals | Three independent CPU readings, separate load, memory and session limits, and expiry of quiet-session warnings |

## What the rollback exercise verifies

The fixture creates a database with the previous release's task, attempt
and effect schema. It inserts a synthetic attempt with a checkpoint ID
and an unacknowledged launch. The current service opens that database,
receives an unknown outcome from a local helper and stops at a cycle
boundary. The disabled watchdog stays paused. The fixture backs up the
database through SQLite and verifies the pending launch using the prior
column set in read-only mode.

A second service start receives matching completion evidence. The exercise
requires one attempt, one accepted result, no new launch request and a
rejected duplicate. The paused copy must still show its original pending
state. This covers additive schema compatibility, pause and recovery.
It does not exercise a binary downgrade or verify checkpoint contents.
Never activate an older producer against live work to repeat this test.

The offline score covers fixture behavior. Verify [direct delivery](peers.md#verify-the-deployment)
from more than one origin independently. Use [live conformance](conformance.md)
and the [desk proofs](../tools/dispatcher/README.md) to establish worker
identity, actual resource limits, rollout revision and provider access.
