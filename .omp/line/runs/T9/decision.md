# T9 decision

## Decision
- Add an owner-scoped delivered-job library on top of the existing persisted `clip_jobs` state instead of copying delivery payloads into a separate library store.
- Expose `GET /jobs?owner_id=...` for delivered-job library items and `GET /jobs/{job_id}/result?owner_id=...` for reopening a delivered result, but bind that requested owner scope to the server-side authenticated owner id before listing/loading persisted jobs.
- Keep the existing delivery manifest serialization intact and wrap it only for reopened/full result navigation, so clip downloads, transcript, summary, source ranges, and platform copy stay sourced from the same delivery data used after processing.
- Generate original source links through the existing asset-store download URL boundary. Firebase storage sources without existing download-token metadata get a token patched onto the blob when the source exists; missing/unlinkable sources return an unavailable state while preserving all other artifacts.
- Firebase `main.py:api` now passes the shared router a full path containing `req.query_string`; the router remains the only place that parses and enforces query `owner_id` assertions.

## Tradeoffs
- The library/result endpoints still accept `owner_id` so the existing private console can keep one URL shape, but it is now an assertion that must match `GRAND_WIZARD_OWNER_ID`; it is not treated as the trust boundary.
- Local listing uses job-store save order as completion recency because persisted jobs do not yet carry timestamps. The response includes `completed_at: null` until a timestamp-bearing persistence schema exists; the UI labels that honestly.
- Existing legacy `GET /jobs/{job_id}` and `/delivery` reads also resolve against `GRAND_WIZARD_OWNER_ID`; an omitted `owner_id` no longer bypasses owner enforcement, and a supplied mismatched assertion returns `404`.
- `POST /jobs/{job_id}/advance` now resolves the same authenticated owner scope before invoking `ClipPipeline.advance()`, and an optional `owner_id` assertion on the query string or request payload must match that scope.

## Alternatives rejected
- A separate library collection/table was rejected because it would duplicate delivery data and add consistency problems before the existing `clip_jobs` model is exhausted.
- Manual trim handles or any editor surface were rejected as explicitly out of scope for this task.
- Search, filters, pagination, retry/delete/rename controls, and failed-job recovery actions were rejected as out of scope for the first delivered-results library.
- Trusting the query-string `owner_id` as the authenticated owner boundary was rejected because any valid owner token could otherwise read, enumerate, or reopen another persisted owner’s delivered results by changing only the URL.
- Trusting advance-route job ids after bearer-token auth alone was rejected because already-delivered jobs would otherwise echo rival delivery data before any owner check.
- Parsing query parameters in `main.py` before calling the router was rejected because it would duplicate route-owned request semantics and risk another owner-scope convention.
