# Review session age

The optional desk hygiene report flags Linux sessions for review only.
The default threshold is 14 days. Set `registration.review_days` to a
positive integer to change the threshold for an individual session.
An invalid threshold keeps that session protected. The report always
marks macOS sessions as protected.

In `hygiene.json`, look for `expiry` set to `review`. Verify the registration
has `creator` set to `coordinator` and matches the observed machine, session
name, creation time and identity. A reused name alone cannot establish
ownership. Record active work, outstanding effects, dirty changes and
unpushed commits privately. This check never sends input, terminates a
session or prunes work. Any cleanup follows the site's own procedures.
