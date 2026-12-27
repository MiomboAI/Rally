# Check optional desk conformance

Run [`dispatch conformance`](../../docs/conformance.md) on the desk after rollout and after changes
to policy, worker routes or machine instructions. Compare the observed
set with the private registry. Record each missing or failing target
and its evidence. Do not treat an incomplete census as a clean pass.

Verify `tools/rally load` separately and check local repair history and
cycle errors on affected destinations. Validate JSON orders for recurring
submissions with `tools/job_lint.py`. Track the responsible producer, owner and verification step
for each gap. Close only after repeating the failed check successfully.
