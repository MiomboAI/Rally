# Check capability currency

After a tool or worker change, run `tools/rally load` from any peer. Compare
each declared executable with current worker evidence and the order's
required capabilities. Check the platform, observation time and allowed
age for each intended target. A failed probe leaves capability unknown.

Use `tools/rally status ID` for a blocked task. Separate an absent executable
from failed authorization, insufficient quota or an unreachable worker.
Never infer access from a declaration. Require a successful fresh probe
after remediation before treating the worker as eligible.
