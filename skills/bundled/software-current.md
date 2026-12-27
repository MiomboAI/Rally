# Check software currency

Rally checks the installed harness against current release evidence on
each destination. It updates supported existing Linux installations and
repeats the version probe. Stale or unknown versions prevent launch.
Compare `current` and `latest` in `tools/rally load`. For macOS and
unsupported installations, use the updater that manages the harness.

Before a manual tool update, confirm the installed version and identify
workloads that depend on it. Follow the site's change process for
software and credentials.

Preserve active work and a recovery plan. After an authorized update,
run `tools/rally load` to check availability and verify the version and
required functionality separately. Confirm that deployed instructions
and registrations still work. Report failed checks before scheduling
new dependent work.
