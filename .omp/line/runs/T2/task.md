# T2 — Add owner auth and runtime config

status: queued · rework: 0 · created: 2026-08-29T05:02:33.972Z

## Spec

# Goal
Remove the next blocker to a usable browser/TestFlight app by adding real runtime configuration and owner-only access control for both the local server and Firebase Cloud Functions entrypoint. The backend must stay runnable without credentials in local/sample mode, but every non-health app endpoint must have a clear owner-auth path before upload/download endpoints are added.

# Acceptance criteria
- Add a typed runtime settings module that reads environment variables without leaking secrets in logs or serialized responses.
- Support at minimum:
  - `GRAND_WIZARD_ENV` (`local` by default; future `production` supported)
  - `GRAND_WIZARD_HOST`
  - `GRAND_WIZARD_PORT`
  - `GRAND_WIZARD_OWNER_TOKEN`
  - `FIREBASE_PROJECT_ID`
  - `FIREBASE_STORAGE_BUCKET`
  - `OPENAI_API_KEY`
  - `OPENAI_TRANSCRIPTION_MODEL`
  - `OPENAI_TTS_MODEL`
  - `OPENAI_TTS_VOICE`
- Update the local CLI/server startup to use settings defaults while preserving explicit `--host` and `--port` overrides.
- Add a shared request-auth check used by the standard-library local server and the Firebase Functions handler.
- `GET /health` remains callable without auth and reports safe service/config readiness only; it must not reveal secrets.
- `POST /jobs/sample` requires owner auth when `GRAND_WIZARD_OWNER_TOKEN` is set and accepts either `Authorization: Bearer <token>` or `X-Grand-Wizard-Owner-Token: <token>`.
- Local development remains usable without setting `GRAND_WIZARD_OWNER_TOKEN`; in that case non-health sample endpoints may run unauthenticated but health must report that owner auth is not configured.
- Firebase Functions entrypoint uses the same router/auth/config path as local server; no duplicate cloud-only auth logic.
- Update `.env.example` with the exact supported variables and safe comments.
- Add deterministic tests for:
  - defaults with no env
  - explicit env parsing
  - secrets redacted from health/config payloads
  - unauthenticated request rejected when token configured
  - bearer/header token accepted
  - local server and shared router behavior remain aligned

# Constraints
- Follow `.omp/line/context/vision.md`: private cloud-first owner access before public SaaS.
- Follow `.omp/line/context/conventions.md`: readable direct code; avoid unnecessary allocations and clever auth abstractions.
- Do not add external dependencies for env loading.
- Do not wire real OpenAI/Firebase clients in this task; only typed config and owner auth.
- Do not implement upload/download endpoints in this task.
- Do not expose secrets in JSON responses, exceptions, logs, or tests.

# Pointers
- Current HTTP route: `grand_wizard_backend/http_api.py`
- Local server: `grand_wizard_backend/server.py`
- Firebase function entrypoint: `main.py`
- CLI: `grand_wizard_backend/__main__.py`
- Env template: `.env.example`
- Tests: `tests/test_foundation.py`
- Product vision now requires Firebase-hosted browser/TestFlight access without depending on the owner’s computer staying online.

## Blast radius (predicted)

- grand_wizard_backend
- tests
- .env.example
- main.py
- Makefile
- pyproject.toml
