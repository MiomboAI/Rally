# Assess fleet health

Run `tools/rally load` and `tools/rally list` from any enrolled member.
Report every worker, including unreachable ones. Compare current load,
task assignments, versions and blockers. A missing machine has unknown
current occupancy. Inspect `tools/rally status ID` for a blocked order.

## Optional desk checks

On a missed automation cycle or periodic review, inspect `dispatch service-status`,
the time and errors in `latest.json`, and `dispatch queue`. A held lock
alone does not prove the scheduler is advancing. Confirm watchdog
coverage and check the service log privately if progress has stopped.

Run `dispatch probe` and inspect `report_alerts` in `requests.json`.
Check the sample age, capacity and meter status on every node.
Compare current observations with active attempts. Keep uncertain work
reserved. Check `dispatch repairs` for outstanding registration drift.
Verify a new cycle after correcting a fault.
