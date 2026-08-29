# T3 — Add Firebase-backed job and asset API

status: queued · rework: 0 · created: 2026-08-29T05:13:02.708Z

## Spec

# Goal
Remove the next blocker toward a browser/TestFlight usable app by adding owner-authenticated HTTP API endpoints for creating clip jobs from uploaded video references, reading job state, and retrieving delivery metadata/assets. The API should work locally with deterministic storage and be shaped for Firebase Firestore/Storage in Cloud Functions.

# Acceptance criteria
- Add typed request/response contracts for creating a clip job from an uploaded video reference, including owner id, source URI, filename, duration, content type, and optional platform ids/config selection.
- Add owner-authenticated routes shared by local server and Firebase Functions:
  - `POST /jobs` creates/runs a clip job from a JSON video reference request and returns the serialized job.
  - `GET /jobs/{job_id}` returns serialized job state when found.
  - `GET /jobs/{job_id}/delivery` returns the delivery manifest when the job is delivered.
  - missing jobs return `404` without leaking internal details.
  - malformed JSON/invalid requests return `400` with safe error payloads.
- Preserve `GET /health` unauthenticated.
- Preserve `POST /jobs/sample` as a deterministic owner-authenticated sample path when an owner token is configured.
- Local runtime must keep job state in the configured local job store long enough for create → get → delivery tests to pass in one process; do not create a new empty store per request.
- Shape Firebase-backed runtime construction so Firestore/Storage adapters can be selected in production settings, but keep local tests network-free.
- If real Firebase clients are not fully constructible without project billing/credentials, fail closed with explicit safe configuration errors instead of silent local fallback in production mode.
- Add deterministic focused tests for create/get/delivery routes, bad JSON, validation failure, missing job, auth enforcement, and shared local/Firebase routing behavior.
- Update `.env.example`, `repo-map.md`, and any command metadata impacted by the new API.

# Constraints
- Follow `.omp/line/context/vision.md`: private cloud-first browser/TestFlight access and timestamp correctness.
- Follow `.omp/line/context/conventions.md`: readable direct code; avoid unnecessary copies of transcript/metadata and repeated media scans.
- Do not implement browser UI in this task.
- Do not implement the iOS app in this task.
- Do not implement real ffmpeg/OpenAI media processing in this task; keep deterministic pipeline behavior but expose the real API shape.
- Do not bypass owner auth on non-health app endpoints.
- Do not expose secrets or stack traces in responses.

# Pointers
- Shared router/auth/settings: `grand_wizard_backend/http_api.py`, `grand_wizard_backend/settings.py`
- Pipeline/job model: `grand_wizard_backend/pipeline.py`, `grand_wizard_backend/domain.py`
- Local/Firebase adapters: `grand_wizard_backend/adapters.py`, `grand_wizard_backend/ports.py`
- Local server/Firebase function entry: `grand_wizard_backend/server.py`, `main.py`
- Tests: `tests/test_foundation.py`

## Blast radius (predicted)

- grand_wizard_backend
- tests
- .env.example
- .omp/line/context/repo-map.md
