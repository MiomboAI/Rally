# Check provider access

Before recurring work or after a provider change, compare the private
worker meter with current provider evidence. Verify authentication, model
access, remaining quota and observation time for every relevant pool.
Use provider-supported expiry metadata locally. Never copy credentials,
print environment variables or attach raw provider responses.

A failed or stale measurement keeps the route ineligible. Report the
affected pool, cause and next safe check. Follow the account's local
renewal procedure. After renewal, refresh the meter and re-run
`tools/rally load` before relying on the route.
