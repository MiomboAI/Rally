# Rally operator skills

Every peer can send orders and see activity. Only workers need a receiving
service. Use `rally` after installation or `tools/rally` from the checkout.
These procedures work without an automation desk.

| Goal | Procedure |
| --- | --- |
| Add a peer or worker | [Enrollment](machine-enrollment.md) |
| Choose a worker and settings | [Routing](lane-routing-policies.md) |
| Start and follow a task | [Orders](lane-launch-and-checkpoint.md) |
| Review an interruption | [Recovery](automatic-resume.md) |
| Verify delivered changes | [Landing](landing-discipline.md) |
| Check worker load and availability | [Fleet health](fleet-health.md) |
| Verify installed tools and registrations | [Capabilities](capability-audit.md), [registration](skill-registration-audit.md) |
| Check provider access and versions | [Credentials](credential-expiry-watch.md), [software](software-current.md) |

## Optional external operations

Deployments with a separate desk can use [scheduled orders](../../automations/dispatcher/README.md),
[watchdogs](../../docs/supervision.md), [conformance](conformance-check.md)
and [desk backup](desk-backup-and-restore.md). The following shell function
is only for desk procedures.

```sh
cd "$HOME/workspace/rally" || exit 1
dispatch() { python3 -I tools/dispatch.py --config dispatcher.json "$@"; }
```

Other optional maintenance procedures include [instruction delivery](front-door-sync.md),
[session census](session-census.md), [session review](session-grooming.md),
[worktree review](worktree-cleanup.md) and [storage review](disk-and-logs.md).
Keep evidence private.
