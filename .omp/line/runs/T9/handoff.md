# T9 handoff

- Firebase `main.py:api` must call the shared router with `req.path` plus `req.query_string`; otherwise owner-scoped library/result requests look like missing-query requests and spoofed legacy assertions are missed.
- Delivered-results library is `GET /jobs?owner_id=...`; the query owner must match the server-side authenticated owner id before the job store is queried.
- Legacy `GET /jobs/{job_id}` and `GET /jobs/{job_id}/delivery` now always load for `GRAND_WIZARD_OWNER_ID`; omitted `owner_id` is not an authorization bypass, and spoofed `owner_id` returns `404`.
- `POST /jobs/{job_id}/advance` is also owner-bound before `ClipPipeline.advance()`; omitted `owner_id` uses `GRAND_WIZARD_OWNER_ID`, and spoofed query/body `owner_id` assertions return `404`.
- Reopened full results are `GET /jobs/{job_id}/result?owner_id=...`; a mismatched owner scope returns `404` before the job is loaded, even with a valid owner token.
- The static console uses the same `renderResults` path for live completion and reopened library results.
- `source_video.download_url === null` means the original upload cannot currently be opened; clips/transcript/captions must still render.
- Manual trim editing, search/filter/pagination, retry, deletion, and renaming remain intentionally absent from the library UI.
