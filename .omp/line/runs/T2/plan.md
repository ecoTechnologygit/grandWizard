# Plan

## Approach
- Add a small typed `grand_wizard_backend.settings` module that reads supported environment variables, applies local-safe defaults, validates enum/port shapes, and exposes only redacted/safe readiness data.
- Thread settings through the shared HTTP router, local standard-library server handler, CLI startup, and Firebase Functions entrypoint so both runtimes use the same config/auth path.
- Add a direct owner-token check for all non-health app endpoints; keep `/health` unauthenticated and report only safe readiness booleans.
- Update `.env.example` to list the exact supported Grand Wizard/OpenAI/Firebase variables without real secrets.

## Files to touch
- `grand_wizard_backend/settings.py`
- `grand_wizard_backend/http_api.py`
- `grand_wizard_backend/server.py`
- `grand_wizard_backend/__main__.py`
- `main.py`
- `.env.example`
- `tests/test_foundation.py`
- `.omp/line/runs/T2/{plan,decision,handoff}.md`

## Focused test plan
- Run focused unittest cases covering settings parsing, health redaction/readiness, owner-token rejection and accepted bearer/header paths, shared router behavior, local server alignment, and Firebase entrypoint import/route adapter behavior.
- Run a quick import check for `main.py` with lightweight fake Firebase modules if Firebase packages are unavailable locally.
