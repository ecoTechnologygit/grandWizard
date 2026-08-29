# Decision

Add upload sessions as a shared HTTP route and typed storage-boundary port rather than a job-pipeline stage.

## Why

- Browser/TestFlight clients need to send large videos directly to Firebase Storage before creating processing jobs; the Cloud Function should only mint instructions and return the resulting `source_uri`.
- Keeping `POST /uploads` in `grand_wizard_backend.http_api.route(...)` preserves the existing local/Firebase route-sharing convention and owner-auth enforcement from T3.
- Keeping upload-session creation separate from `ClipPipeline` avoids making `/uploads` require Firestore/OpenAI/job processing dependencies.

## Tradeoffs

- Upload object paths are deterministic from owner id, filename, byte size, and duration. This is predictable and testable, but repeated identical metadata will intentionally target the same object path until a later resumable-upload record model exists.
- Local mode returns `local://uploads/...` PUT instructions instead of persisting bytes. That keeps deterministic tests credential-free and avoids encouraging local/proxy media-byte handling in Functions.
- Production mode depends on the Firebase Storage blob resumable-upload-session boundary and returns a safe `503` when configuration or bucket capabilities are missing.

## Alternatives rejected

- Proxying bytes through `POST /uploads`: rejected by the task and by the media-byte copy constraint.
- Adding upload sessions as a Firestore-backed job state: premature before resumable upload completion callbacks or client UI exist.
- Using caller-provided storage paths: rejected because the API must owner-scope paths and prevent filename traversal at the source.
