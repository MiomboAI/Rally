# Rally deployment templates

Every member can send orders and see activity. Only workers receive
orders and run tasks. Keep configured copies private.

- Configure [peer delivery](../docs/peers.md) with a shared roster.
  The [example](rally.example.json) includes local worker settings.
  An initiator-only peer needs the CLI and roster, with no receiver.
- Workers use the [receiver service](rally.service) and render
  [scope properties](rally-lane.scope.in) per attempt. Deploy these files
  at the same revision as the worker code.
- Read the [shared instructions](universal-instructions.md) with
  `tools/rally instructions --guide` or use the
  [skill integration](machine-front-door.md).

## Optional external automations

The [desk guide](../tools/dispatcher/README.md) covers scheduled orders
using the [JSON runner](../automations/dispatcher/README.md) and
[cron example](orchestrator.cron). For desk [supervision](../docs/supervision.md)
choose [cron](dispatcher-watchdog.cron), a [systemd timer](dispatcher-watchdog.timer)
with its [service](dispatcher-watchdog.service), or a macOS
[LaunchAgent](dispatcher-watchdog.launchd.plist).
