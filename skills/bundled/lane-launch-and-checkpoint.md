# Submit and observe a Rally lane

On any [enrolled machine](../../docs/peers.md), use `rally` after
installation or `tools/rally` from the checkout. Check worker availability
and send a direct order.

```sh
rally load --human
rally submit --project sample --target node-a --scope read-only \
  --task "Review the retry logic."
```

Use the exact target if specified. Omit it for automatic placement.
Save the request ID and every committed task ID. For an uncertain
response use `rally receipt "$request_id"` from the original machine and
project context. Never submit a second order to resolve uncertainty.

Set `task_id` to one committed ID. Check settings, confinement, blockers
and progress. A wait timeout leaves the task running.

```sh
rally list --human
rally status "$task_id"
rally wait "$task_id" --timeout 600
```

At the origin, [save the verified review](../../docs/requests.md#save-a-review)
to a new private file. Repeat for each committed ID.

Direct orders do not opt into cross-machine replay. An optional desk replay exercise
requires a declared non-secret file set of at most 16 MiB. Publish a
consistent snapshot atomically. Confirm a verified checkpoint before
relying on recovery. A successor reads its input in `RALLY_CHECKPOINT_DIR`.
Verify the requested output before closing the task.
