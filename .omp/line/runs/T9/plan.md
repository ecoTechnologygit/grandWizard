# T9 plan

## Rework approach
- Add a server-side authenticated owner id to runtime settings, sourced from `GRAND_WIZARD_OWNER_ID` with the existing private-console owner id as the local default.
- Treat `owner_id` on delivered library/result requests as a client-selected scope that must match the authenticated owner context before any job-store query or job load.
- Keep successful owner-browser library/result behavior unchanged, including delivered-only filtering, newest-first ordering, recognizable filenames, source-video link status, and reused delivery detail rendering.
- Adjust the focused backend tests so the same valid owner token cannot list or reopen a delivered job whose persisted owner is `other-owner`, even when the request supplies `owner_id=other-owner`.

## Files expected to touch
- `grand_wizard_backend/settings.py`
- `grand_wizard_backend/http_api.py`
- `tests/test_http_api.py`
- `tests/test_foundation.py`
- `.env.example`
- `.omp/line/runs/T9/plan.md`
- `.omp/line/runs/T9/decision.md`
- `.omp/line/runs/T9/handoff.md`

## Focused test plan
- Run only targeted HTTP API unit tests for the delivered library and reopened-result behavior.
- Include one settings parsing check if the new authenticated owner setting needs direct coverage.
