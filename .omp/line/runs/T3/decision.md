# T3 decision

Use the existing standard-library shared router as the single API boundary and keep Firebase runtime construction fail-closed inside `runtime_pipeline_factory`/`build_runtime_pipeline` rather than adding Firebase-only route handling.

## Why
- Local server and Firebase Functions already share `route(...)`; keeping all job routes there prevents auth, CORS, safe-error, and path-normalization drift.
- `ClipJobCreateRequest` carries the uploaded-video reference and optional platform selection into the deterministic pipeline without copying full job metadata into a second request model.
- `make_handler(...)` captures one local runtime pipeline/store per server process so create → get → delivery works without external services.
- Production runtime construction explicitly requires owner auth, Firebase project/bucket config, and injected/constructible Firestore and Storage clients. Missing pieces raise `RuntimeConfigurationError` and HTTP returns a safe 503 instead of silently switching to local memory.
- Rework #1 validates required production settings before invoking Firebase factories, then wraps low-level Firestore/Storage construction exceptions in one safe configuration message so SDK tracebacks, credential text, billing errors, and secrets do not enter HTTP responses.

## Tradeoffs
- Production still uses deterministic media/transcription/text components behind Firebase state/storage because real ffmpeg/OpenAI work is out of scope for this task.
- Response contracts wrap domain types and the router returns the serialized domain payload directly to preserve the current top-level job/manifest API shape.
- Local direct-router calls share a cached fallback pipeline when no factory is supplied; tests that need isolation inject their own factory.
- The wrapped Firebase construction message intentionally does not include the original exception text. This sacrifices detail in HTTP responses to preserve safe fail-closed behavior; the exception chain remains available to in-process logging/debugging if added later.

## Alternatives rejected
- Separate local and Firebase route implementations: easier to specialize, but would invite auth and validation drift.
- Creating a new local pipeline per HTTP request: simple, but fails the required read-after-create behavior.
- Falling back to local stores in production when Firebase clients are absent or not constructible: convenient in emulators, but unsafe for owner-only cloud deployment because state would disappear per process/request.
- Catching Firebase SDK failures only in `main.api`: would protect the deployed entry point but leave the shared route/factory path and tests with a second convention.
