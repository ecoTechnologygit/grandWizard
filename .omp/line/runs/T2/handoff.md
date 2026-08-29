# Handoff

- `RuntimeSettings.from_env()` is the single source for supported runtime variables.
- Pass settings into `make_handler(..., settings=...)` in tests to avoid dependence on the caller's shell env.
- `route(...)` owns owner-token enforcement for non-health endpoints; local server and Firebase only forward headers.
- `/health` is intentionally unauthenticated and returns readiness booleans, not configured secret values.
- Add future upload/download routes behind the same shared router auth check before running pipeline work.
- `to_primitive(RuntimeSettings)` returns the safe config payload to avoid accidental secret serialization.
