# Schedule a Rally order

The coordinator manages recurring submissions. Each scheduled occurrence
issues a new order through the same delivery path as an interactive
request. Direct submissions from any peer work independently of this
automation. Use a separate [watchdog](../../docs/supervision.md) for the
desk service. The scheduler account needs [peer configuration](../../docs/peers.md)
just like any other origin. Use `--config PATH` for a non-default peer
roster. The wrapper still honors an existing `rally_config` reference in a
private `dispatcher.json`. It submits directly through the peer CLI.

1. Copy [submit.job](submit.job) to private storage on the desk. Write a
   JSON object containing `project` and `task` and any required settings.
   Use `target` for a particular machine and `agents` for a group. Omit
   the target for automatic placement. Keep sensitive data out of jobs.
2. Validate the file from the desk checkout with
   `python3 -I tools/job_lint.py "$HOME/workspace/sample.job"`. This checks
   the request syntax without submitting. The destination handles admission.
3. Adapt [the cron example](../../templates/orchestrator.cron) for the
   intended recurrence. The runner reads the file once, validates it and
   rebuilds a fixed argument vector. Never source the file or pass it to
   a shell. Preserve existing work when retiring old scheduled producers.
4. Save the request ID and every committed task ID in private scheduler
   output. Check `tools/rally status "$task_id"` and `tools/rally list`.
   Resolve a lost reply with `tools/rally receipt "$request_id"` from the
   same account before issuing another order. Pausing the trigger leaves
   accepted tasks on their destinations.

## Retry the same occurrence

Before the first send, persist a unique occurrence ID alongside the
approved request. Include the schedule name and the original scheduled
UTC instant, for example `sample-review/2030-04-09T09:15:00Z`. Pass it
with `--occurrence` on every attempt from the same origin. The wrapper
derives the same request ID each time. If the scheduler already has a
32-character lowercase hexadecimal Rally key, use `--key` instead.
Do not regenerate either ID from the retry time or change the task under
the same ID. Without either flag the wrapper retains one-off behavior
and warns that another invocation will create a new request.

To replace a producer, list its triggers and outstanding receipts first.
Keep one active trigger per occurrence. Recover previously sent orders
by their existing IDs before switching. Check old receipts and the new
sender's outbox before retiring a compatibility path.
