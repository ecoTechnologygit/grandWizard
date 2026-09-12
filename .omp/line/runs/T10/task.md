# T10 — Run media jobs server-side after creation

status: queued · rework: 0 · created: 2026-08-31T00:17:05.745Z

## Spec

## Goal
After the private owner uploads a source and calls `POST /jobs`, create one durable execution intent and let a backend-owned worker run the typed media pipeline to a terminal state. The create request must return after the job and its queue/outbox intent are durably recorded; it must not depend on the browser remaining open or on an HTTP request doing media work. A Firebase-supported queue/trigger plus a Firestore-backed lease (or an equivalent durable single-worker mechanism) loads each job, advances its persisted stages, and schedules continuation until `delivered` or terminal `failed`. The console creates/uploads once, then polls owner-scoped job state and reads the result/delivery only.

## Acceptance criteria
- **Enqueue and start semantics**
  - An authenticated `POST /jobs` validates the request against the configured owner, persists the requested platform IDs/configuration needed for a later run, and creates one logical durable execution/outbox item containing the job ID and the persisted state/version to process. The queue item contains no media bytes and cannot override owner, source, or platform configuration.
  - The route returns `201` with the existing job payload only after the job and a retryable queue intent are durably recorded; a queue/transaction failure returns a non-success response (or leaves an explicitly retryable outbox) and never reports a successfully queued job that has no execution path. A fake-queue test proves the route records/enqueues without invoking media processing synchronously.
  - One concrete Firebase production trigger/queue is wired to the worker, and local tests have a deterministic injected queue/worker adapter. A worker invocation can start after the create HTTP request and after the browser has gone away; production execution is not an unbounded background thread in the HTTP handler.
- **Worker lease and durable state**
  - The worker claims a job with a transactional compare-and-set/versioned lease keyed by job ID and expected state-history step. At most one live lease can execute a step; an expired lease can be reclaimed, and the service-trigger identity—not an owner query/body—authorizes execution.
  - The worker reloads the latest persisted job before an attempt and commits each logical stage result (state, monotonic `state_history`, stage outputs, and lease metadata) before acknowledging the queue item or scheduling the next item. Reconstructing a pipeline/worker instance loses no required progress; a fresh read sees the same state and outputs. The existing `ClipJob` workflow order is preserved, with `delivered` and `failed` terminal.
  - A stale or duplicate queue item whose expected version was already committed is acknowledged as a no-op and cannot skip a stage or append a second history event. A successful step schedules the next expected version idempotently. Deterministic tests cover lease contention/expiry and a worker restart from an intermediate persisted state.
- **Idempotent retries**
  - Queue delivery is treated as at-least-once. A simulated worker failure after a stage has completed, followed by redelivery, does not duplicate persisted stage outputs, state-history entries, rendered assets, or delivery manifests; terminal jobs are safe no-ops. If an external stage must be retried before its checkpoint is committed, the stage/asset boundary reuses or overwrites by stable job-scoped identity rather than producing a second logical result. A fake processor/store test proves a retry eventually reaches exactly one `delivered` result.
  - Retryable worker errors leave the last committed non-terminal state available for retry; non-retryable or retry-exhausted errors are terminalized once. Exceptions are not swallowed or allowed to cause an infinite queue/browser loop.
- **Browser and HTTP execution boundary**
  - `web/app.js` never calls `POST /jobs/{job_id}/advance` and sends no browser-supplied advance payload. After `POST /jobs` it polls `GET /jobs/{job_id}` with the existing owner token/scope until `delivered` or `failed`, then fetches `/result` (or delivery) only for a delivered job. A deterministic web contract test asserts the request sequence contains upload, direct Storage upload, create, state reads, and result read, with zero `/advance` calls.
  - The public owner HTTP router has no path that performs `pipeline.advance`; remove `/advance` or restrict any callback path to authenticated internal worker requests. Owner-facing reads remain read-only and continue to use the existing JSON contracts.
- **Owner isolation and failure surfacing**
  - Owner authentication remains required for `/uploads`, `/jobs`, state, result, and delivery reads. The job owner is derived/validated from the authenticated owner scope at creation, is never taken from a worker message, and cannot be changed by a query/body spoof. A different owner receives the existing generic `404` with no job ID, source URI, failure detail, or delivery metadata; worker events cannot be used as a read or execution capability for another owner.
  - When processing fails, the worker persists one `failed` state with a non-empty, owner-safe `failure_reason`, clears/releases its lease, and completes/retries the queue according to the configured policy so the job cannot remain silently stuck. `GET /jobs/{id}` for the owner returns the durable failed payload (HTTP 200 under the current state-read contract); delivery/result remain unavailable. The browser treats `failed` as terminal, stops polling, and surfaces only the safe reason without stack traces, credentials, signed URLs, or other owner data. Tests cover a stage exception, retry exhaustion, owner read, cross-owner `404`, and no result fetch after failure.
- **Focused verification**
  - Add deterministic backend tests for create-plus-enqueue ordering/failure, worker progression through persisted states, lease/CAS duplicate delivery, retry/restart behavior, terminal failure persistence, and owner isolation. Extend the existing HTTP tests rather than depending on a live Firebase/OpenAI/Cloud Tasks service.
  - Extend `web/app.test.js` for polling/no-advance behavior and failed-terminal handling. Keep tests focused on the queue/worker/API/browser contracts; the full media algorithms and unrelated performance optimizations remain covered by their existing tests/cards.

## Constraints
- Keep the direct-to-Storage upload/session contract and existing owner token/access-pass model. Do not introduce public multi-user accounts, browser-held service credentials, or a worker endpoint callable with an owner token.
- Use the existing typed `ClipJob` state machine and Firestore-backed job records as the source of truth. Queue delivery may be at-least-once; correctness comes from lease/version checks, durable checkpoints, stable job-scoped identities, and terminal no-ops—not an untestable exactly-once claim.
- Choose and wire one supported Firebase scheduler/trigger for production, hiding it behind an explicit queue/lease boundary so local deterministic tests do not require cloud credentials. If the queue needs deployment/configuration changes, fail closed when they are absent rather than silently falling back to local state or request-time execution.
- Do not redesign media selection, transcription, clipping, delivery, unique ID generation, source materialization, or granular stage-output persistence except where a minimal change is required for a safe worker boundary. Integrate with I3/I4/I10 instead of duplicating their work; the worker must consume persisted platform configuration and any checkpoints they establish.
- Keep the browser change limited to replacing execution-by-advance with state polling and safe terminal-failure handling; do not add unrelated UI or polling features. Preserve the existing delivered result/delivery payloads and generic error responses.
- Worker retries must release/reclaim leases deterministically, never hold a lease forever, and must not acknowledge work before a durable state commit. Log internal diagnostics server-side but expose only safe failure text to the owner.

## Pointers
- `grand_wizard_backend/http_api.py:61-103,140-195,224-287,340-349` — shared routing, current create/advance handlers, owner-scoped state/result reads, and create payload parsing.
- `grand_wizard_backend/pipeline.py:74-144,191-200,216-299` — current create/run/advance state machine, derived job identity, and local/Firebase pipeline factories.
- `grand_wizard_backend/ports.py:28-63,233-241` — create request (including currently non-persisted platform selection) and `JobStateStore` boundary.
- `grand_wizard_backend/adapters.py:60-84,109-141` — local and Firestore job stores that need durable/transactional worker coordination.
- `grand_wizard_backend/settings.py:20-76` — configured owner identity/auth and production fail-closed settings.
- `main.py:3-42` — current public Firebase HTTP function entrypoint where a private worker trigger must be wired separately.
- `grand_wizard_backend/server.py:19-75` — local HTTP lifecycle and deterministic worker/queue injection seam.
- `web/app.js:229-244,280-363,374-380` — safe API errors, browser `/advance` recursion, create workflow, and result fetch.
- `tests/test_http_api.py:54-110,191-294,395-557` — create/state/delivery, owner isolation, current advance route, error, auth, and local HTTP persistence contracts.
- `tests/test_foundation.py:151-160,350-645` — state-history invariants, local server/Firebase entrypoint behavior, and Firestore store double.
- `web/app.test.js:95-209,313-380` — current browser request sequence and safe error-stage coverage.
- `.omp/line/context/vision.md:9-53` — cloud-first, recoverable, observable private job requirements.

## Blast radius (predicted)
- `grand_wizard_backend/http_api.py`
- `grand_wizard_backend/pipeline.py`
- `grand_wizard_backend/ports.py`
- `grand_wizard_backend/adapters.py`
- `grand_wizard_backend/settings.py`
- `grand_wizard_backend/server.py`
- `main.py`
- `web/app.js`
- `tests/test_job_worker.py` (new focused worker tests, if a new module is clearer)
- `tests/test_http_api.py`
- `tests/test_foundation.py`
- `web/app.test.js`

_Promoted from idea I2._

## Blast radius (predicted)

- grand_wizard_backend/http_api.py
- grand_wizard_backend/pipeline.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/adapters.py
- grand_wizard_backend/settings.py
- grand_wizard_backend/server.py
- main.py
- web/app.js
- tests/test_job_worker.py
- tests/test_http_api.py
- tests/test_foundation.py
- web/app.test.js
