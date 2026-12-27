# Rally tools

Use the [Rally client](../docs/requests.md) from any enrolled machine.
`python3 -I tools/request.py` is the equivalent Python entry point.

```sh
tools/rally load
tools/rally submit --project sample --task "Check the migration guide." --scope read-only
tools/rally list
tools/rally status "$task_id"
```

The [destination service](../docs/peers.md) owns reservation, launch,
observation and recovery. Only that service should invoke internal launch
helpers for fleet work. Ordinary local development needs no service.

## Desk automations and proofs

Use `python3 -I tools/dispatch.py --config dispatcher.json` from the
coordinator checkout for the [operator procedures](dispatcher/README.md).
Desk task queries cover the desk store. Query Rally for fleet-wide work.

| Operator goal | Entry point |
| --- | --- |
| Review policy, capability and meter evidence | `probe`, [`conformance`](../docs/conformance.md) |
| Schedule a recurring order | [JSON job runner](../automations/dispatcher/README.md) |
| Explain a desk decision | `why ID`, `status ID` |
| Fence a desk task's future results and retries | `cancel ID` |
| Review registration drift | `repairs` and [sync procedures](../docs/sync.md) |
| Confirm report registration and acknowledgement | `reports` and [receipt checks](../docs/requests.md#operational-reports) |
| Supervise the desk | [Watchdog and service controls](../docs/supervision.md) |
| Verify recovery on two disposable scopes | `proof node-a node-b` |
| Verify a disposable provider order | `real-proof --project sample --target node-a` |

Run the repository tests with `python3 -S -m unittest discover -s tests -v`.
Use provider proofs separately to establish worker and provider evidence.
Keep all deployment reports and task output private.
