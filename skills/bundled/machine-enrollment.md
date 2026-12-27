# Add a Rally peer or worker

Add the machine's stable device identity to `members` in each peer's private
[Rally roster](../../docs/peers.md). List execution hosts in `workers`.
Omitting that list preserves discovery across all members.

An initiator-only peer is ready with its CLI and roster. It needs no
listener, native worker setup or automation desk.

For a worker, verify the pinned launcher, resource limits, current harness,
canonical repositories, provider meter, registrations and confinement.
For [macOS execution](../../docs/native-macos.md), also check the local
enrollment file and runtime sandbox. Start the receiver.

Run `rally doctor --live`, `rally load` and `rally list` from the new peer.
For a new worker, verify a task from another peer. Check that the task
uses its assigned workspace and leaves existing sessions undisturbed.

Before retiring a worker, reconcile active attempts, pending sends and
effects. Preserve work and evidence while updating the roster.
