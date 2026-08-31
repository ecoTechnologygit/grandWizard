# T14 — Surface failed job states without infinite polling

status: queued · rework: 0 · created: 2026-08-31T00:17:16.104Z

## Spec

## Goal
Make the private browser console treat the backend's HTTP-200 `state: "failed"` job payload as a terminal processing failure. The workflow must stop issuing `/advance` requests (and must not attempt a delivered-only result fetch), reject at the `job-process` stage so the status timeline is visibly failed, and show the persisted `failure_reason` to the owner as safe text. A delivered job must continue through its existing result-fetch and rendering path. This gives the owner a deterministic, actionable outcome instead of a tab that hangs while repeatedly advancing a failed job.

## Acceptance criteria
1. **Failed response is terminal and bounded.** Extend the dependency-free web contract fixture so upload/create succeeds and an HTTP-2xx `/jobs/{job_id}/advance` response returns `state: "failed"` with a non-empty `failure_reason`. The workflow settles by rejecting a `ConsoleError` whose `stage` is `"job-process"`; it makes exactly one advance request, makes no subsequent advance request, and makes no `/result` request. The test must use a finite completion assertion (for example, a rejecting fake on any second advance plus a bounded wait), proving the client cannot recurse/poll forever. If a failed state is present before the first advance, it likewise makes no advance request and surfaces the same processing failure.
2. **Processing step is visibly failed, not done.** The status timeline contains a `data-step="job-process"` item between job creation and delivery. When the failed workflow reaches the existing error-handling path, that item receives the existing `is-error` state (and the error card is shown); it must not receive `is-done` or remain active. Cover the class/state transition with the browser/UI contract fixture used by the web tests.
3. **Failure reason is owner-visible and safe.** The error card displays a fixed processing-failure label plus the usable `failure_reason`, after applying the existing text-safety convention (`sanitizeText` and text-node/`textContent` or equivalent HTML escaping). A reason containing markup or control characters is shown as literal/escaped text and cannot create elements or execute script; a missing or blank reason uses a fixed generic processing-failure message rather than `undefined`, a raw payload, or an unhandled exception. Do not expose the owner token or unrelated response fields in the generated message.
4. **Delivered success path is preserved.** Keep the existing delivered contract green: a created job that advances through an intermediate state to `delivered` performs the expected advance calls, fetches `/jobs/{job_id}/result` exactly once, resolves with the delivery payload, marks `job-process` and `delivery-fetch` done, and does not show the error card.
5. **No recovery workflow is added.** The change only recognizes and surfaces the terminal failed state; it does not add retries, timers, background polling, re-drive controls, or backend state/serialization changes.

## Constraints
- Client-only scope: consume the existing serialized `state` and `failure_reason` fields; do not alter pipeline state transitions, HTTP status codes, persistence, authentication, or the delivery/result API.
- Preserve current auth/network/HTTP error handling and the delivered result shape. Keep the implementation dependency-free and deterministic under the existing web contract test command.
- Use the existing status/error rendering conventions rather than inserting failure text as unsanitized HTML. Keep the failure reason readable for the authenticated owner while avoiding new credential or unrelated-payload exposure.
- The only newly terminal state in this card is the backend-defined `failed` state; unknown states must not be silently treated as delivered or as a recovery opportunity.

## Pointers
- `grand_wizard_backend/domain.py:255-300` — `ClipJob` terminal-state and non-empty `failure_reason` invariant.
- `grand_wizard_backend/pipeline.py:91-100` — backend `run`/`advance` behavior; failed jobs are terminal and returned unchanged.
- `grand_wizard_backend/http_api.py:155-195` — owner-authorized `/advance` returns the serialized job with HTTP 200, including an already-failed state.
- `web/app.js:280-293` — recursive `advanceJobUntilDelivered` loop currently stops only on `delivered`.
- `web/app.js:337-362` — workflow currently marks processing done and fetches delivered-only results after the loop.
- `web/app.js:560-578,813-818` — step-state/error-card handling and safe text display.
- `web/index.html:107-113` — status timeline markup (currently missing the processing step) and owner error card.
- `web/app.test.js:95-209` — delivered workflow contract; `313-380` — existing safe error-stage contracts.

_Promoted from idea I6._

## Blast radius (predicted)

- web/app.js
- web/index.html
- web/app.test.js
