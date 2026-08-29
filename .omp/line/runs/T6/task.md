# T6 — Bind resumable upload sessions to browser origin

status: queued · rework: 0 · created: 2026-08-29T06:27:11.403Z

## Spec

# Goal
Fix the live browser upload blocker by creating Firebase Storage resumable upload sessions with the requesting browser `Origin`, so Google Cloud Storage returns CORS-readable direct upload responses to the hosted console.

# Acceptance criteria
- `POST /uploads` accepts the HTTP `Origin` header as request context without trusting or serializing it as a client body field.
- Firebase upload-session creation passes a safe browser origin through to `blob.create_resumable_upload_session(..., origin=...)` when the header is present.
- Missing origin remains supported for CLI/local callers and existing curl smoke tests.
- Unsafe/malformed origins are ignored or rejected safely without exposing secrets/tracebacks.
- Local upload-session behavior remains deterministic and credential-free.
- Focused tests prove origin propagation, missing-origin compatibility, invalid-origin safety, and no token leakage in error payloads.
- Repo-map or decisions are updated only if a reusable convention/decision emerges.

# Constraints
- Do not change the `/uploads` JSON body contract or require clients to send origin in payload.
- Do not proxy media bytes through Functions.
- Do not expose owner tokens, Firebase credentials, stack traces, upload URLs, or internal exception details in errors.
- Preserve current owner-auth behavior and health route behavior.

# Pointers
- Route context: `grand_wizard_backend/http_api.py`
- Upload request/port: `grand_wizard_backend/ports.py`
- Firebase adapter: `grand_wizard_backend/adapters.py`
- Tests: `tests/test_http_api.py`, `tests/test_foundation.py`
- Live symptom: hosted page can create `POST /uploads`, but browser direct `PUT` to the returned GCS resumable upload URL fails with `TypeError: Failed to fetch`; curl shows actual `PUT` response lacks `Access-Control-Allow-Origin` when the resumable session was created server-side without `origin`.

## Blast radius (predicted)

- grand_wizard_backend/http_api.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/adapters.py
- tests/test_http_api.py
- tests/test_foundation.py
- .omp/line/context/repo-map.md
- .omp/line/context/decisions.md
