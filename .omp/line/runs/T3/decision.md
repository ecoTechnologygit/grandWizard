# T3 decision

Use the existing standard-library shared router as the single API boundary and extend it with JSON job/delivery routes rather than introducing a separate local app or Firebase-only handler.

## Why
- Local server and Firebase Functions already shared `route(...)`; keeping all job routes there prevents auth, CORS, safe-error, and path normalization drift.
- `ClipJobCreateRequest` carries the uploaded-video reference and optional platform selection into the deterministic pipeline without copying full job metadata into a second request model.
- `make_handler(...)` now captures one local runtime pipeline/store per server process so create → get → delivery works without external services.
- Production runtime construction explicitly requires owner auth, Firebase project/bucket config, and injected Firestore/Storage clients. Missing pieces raise `RuntimeConfigurationError` and HTTP returns a safe 503 instead of silently switching to local memory.

## Tradeoffs
- Production still uses deterministic media/transcription/text components behind Firebase state/storage because real ffmpeg/OpenAI work is out of scope for this task.
- Response contracts wrap domain types and the router returns the serialized domain payload directly to preserve the current top-level job/manifest API shape.
- Local direct-router calls share a cached fallback pipeline when no factory is supplied; tests that need isolation inject their own factory.

## Alternatives rejected
- Separate local and Firebase route implementations: easier to specialize, but would invite auth and validation drift.
- Creating a new local pipeline per HTTP request: simple, but fails the required read-after-create behavior.
- Falling back to local stores in production when Firebase clients are absent: convenient in emulators, but unsafe for owner-only cloud deployment because state would disappear per process/request.
