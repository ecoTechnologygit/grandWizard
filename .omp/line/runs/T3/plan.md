# T3 plan

## Approach
- Extend the typed port contracts for job creation from an uploaded video reference, including owner id, source metadata, content type, and optional platform id/config selection fields.
- Add a runtime pipeline builder that chooses deterministic local stores in local mode and fails closed with explicit safe configuration errors in production when Firebase clients are not injected/available.
- Expand the shared HTTP router to accept request bodies, parse JSON safely, enforce owner auth on every non-health endpoint, and serve `POST /jobs`, `GET /jobs/{job_id}`, `GET /jobs/{job_id}/delivery`, plus the existing sample path.
- Update local server and Firebase entrypoint to pass bodies into the same router and to keep one local pipeline/store alive per process where needed.
- Update `.env.example`, repo map, and command metadata only where the API surface/runtime construction changed.

## Files to touch
- `grand_wizard_backend/ports.py`
- `grand_wizard_backend/pipeline.py`
- `grand_wizard_backend/http_api.py`
- `grand_wizard_backend/server.py`
- `main.py`
- `tests/test_foundation.py`
- `.env.example`
- `pyproject.toml` if command/API metadata needs a note
- `.omp/line/context/repo-map.md`
- `.omp/line/context/decisions.md`

## Focused test plan
- Add deterministic unit tests for create/get/delivery route success, bad JSON, validation error, missing job, auth enforcement, persistent local server store, shared `/api/...` Firebase-style routing, and production fail-closed configuration.
- Run only the focused foundation tests that cover the changed API/server/Firebase paths and a quick import smoke check through the Firebase entrypoint fake modules.
