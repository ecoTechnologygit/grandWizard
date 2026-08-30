# T9 decision

## Decision
- Add an owner-scoped delivered-job library on top of the existing persisted `clip_jobs` state instead of copying delivery payloads into a separate library store.
- Expose `GET /jobs?owner_id=...` for delivered-job library items and `GET /jobs/{job_id}/result?owner_id=...` for reopening a delivered result with the persisted job state, existing delivery manifest, and original-source access status.
- Keep the existing delivery manifest serialization intact and wrap it only for reopened/full result navigation, so clip downloads, transcript, summary, source ranges, and platform copy stay sourced from the same delivery data used after processing.
- Generate original source links through the existing asset-store download URL boundary. Firebase storage sources without existing download-token metadata get a token patched onto the blob when the source exists; missing/unlinkable sources return an unavailable state while preserving all other artifacts.

## Tradeoffs
- The first library intentionally requires `owner_id` as an explicit owner scope because the current private API authenticates with one owner token while job records persist `owner_id` separately. This keeps cross-owner job records hidden in the new library/result flow without introducing a broader identity model.
- Local listing uses job-store save order as completion recency because persisted jobs do not yet carry timestamps. The response includes `completed_at: null` until a timestamp-bearing persistence schema exists; the UI labels that honestly.
- Existing legacy `GET /jobs/{job_id}` and `/delivery` behavior remains available, with optional owner filtering when `owner_id` is supplied, to avoid a wider API cutover outside this task.

## Alternatives rejected
- A separate library collection/table was rejected because it would duplicate delivery data and add consistency problems before the existing `clip_jobs` model is exhausted.
- Manual trim handles or any editor surface were rejected as explicitly out of scope for this task.
- Search, filters, pagination, retry/delete/rename controls, and failed-job recovery actions were rejected as out of scope for the first delivered-results library.
