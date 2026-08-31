# Plan

## Approach
- Add a narrow injectable identifier generator for opaque upload-session and job/source/asset roots using UUIDv4 by default.
- Extend upload contracts to expose `upload_session_id` and use it in owner-scoped upload paths while retaining the sanitized filename leaf.
- Carry the upload session ID through browser/API job creation into `MediaSource.source_id`; mint fresh IDs for direct/legacy job creation and every new job.
- Root deterministic local and production asset IDs, URIs, and temp/storage paths in the generated job ID while preserving legacy serialized IDs on decode/load.
- Preserve all existing owner auth, bucket, traversal, and owner-prefix source validation checks.

## Files expected to touch
- `grand_wizard_backend/ports.py`
- `grand_wizard_backend/pipeline.py`
- `grand_wizard_backend/adapters.py`
- `grand_wizard_backend/http_api.py`
- `grand_wizard_backend/serialization.py` if decode defaults need adjustment
- `web/app.js`
- focused tests under `tests/` and `web/app.test.js`

## Test plan
- Focused backend pytest cases for upload uniqueness/path shape, job/source/asset ID uniqueness, serialization/legacy readability, auth/source validation, and Firebase-shaped persistence.
- Focused browser console test proving upload response session ID is carried into job creation.
- Avoid project-wide suites/formatters; run only targeted test files/cases touched by this task.
