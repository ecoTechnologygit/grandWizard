# T4 — Add Firebase Storage upload sessions

status: queued · rework: 0 · created: 2026-08-29T05:52:04.822Z

## Spec

# Goal
Remove the next blocker toward browser/TestFlight video ingestion by adding owner-authenticated upload-session APIs that let clients upload large videos directly to Firebase Storage without routing video bytes through the Cloud Function or requiring the owner’s computer to stay online.

# Acceptance criteria
- Add typed upload request/response contracts for a raw video upload session, including owner id, filename, content type, byte size when known, duration when known, generated source URI, and upload instructions.
- Add shared owner-authenticated routes for local server and Firebase Functions:
  - `POST /uploads` creates an upload session and returns upload URL/instructions plus the `source_uri` to use with `POST /jobs`.
  - malformed JSON/invalid upload requests return safe `400` payloads.
  - Firebase/runtime configuration failures return safe explicit `503` payloads, not `500` or tracebacks.
- Preserve unauthenticated `GET /health` and existing job routes from T3.
- Local mode returns deterministic local upload instructions that tests can use without network or Firebase credentials.
- Production mode uses the Firebase Storage bucket boundary to create a resumable/direct upload session or an equivalent Firebase Storage upload instruction suitable for browser and iOS clients; it must not accept full video bytes through the Cloud Function.
- Uploaded object paths are deterministic and owner-scoped, e.g. under `uploads/{owner_id}/...`, and avoid unsafe filename traversal.
- `POST /jobs` works with the returned `source_uri` contract.
- Add deterministic focused tests for local upload sessions, invalid uploads, auth enforcement, production Firebase upload-session adapter behavior using fakes, and no regression to create/get/delivery routes.
- Update `.env.example`, `repo-map.md`, and any command/API notes impacted by upload sessions.

# Constraints
- Follow `.omp/line/context/vision.md`: browser/TestFlight ingestion, private cloud-first access, timestamp correctness.
- Follow `.omp/line/context/conventions.md`: readable direct code and no avoidable copies of media bytes.
- Do not implement browser UI in this task.
- Do not implement iOS app in this task.
- Do not run real OpenAI/ffmpeg processing in this task.
- Do not stream or proxy full video bytes through Cloud Functions.
- Do not expose owner token, Firebase credentials, stack traces, or internal exceptions in responses.

# Pointers
- Existing routes/auth: `grand_wizard_backend/http_api.py`
- Runtime construction: `grand_wizard_backend/pipeline.py`, `main.py`
- Storage adapter boundary: `grand_wizard_backend/adapters.py`, `grand_wizard_backend/ports.py`
- Tests: `tests/test_http_api.py`, `tests/test_foundation.py`
- Live project: `grand-wizard-ai-clipper`; deployed URL currently `https://api-zdxmbttnea-uc.a.run.app`.

## Blast radius (predicted)

- grand_wizard_backend
- tests
- .env.example
- .omp/line/context/repo-map.md
- main.py
