# T9 handoff

- Delivered-results library is `GET /jobs?owner_id=...`; it returns delivered jobs only, newest by job-store save/update order.
- Reopened full results are `GET /jobs/{job_id}/result?owner_id=...` and wrap the existing persisted job plus delivery manifest.
- The static console uses the same `renderResults` path for live completion and reopened library results.
- `source_video.download_url === null` means the original upload cannot currently be opened; clips/transcript/captions must still render.
- Manual trim editing, search/filter/pagination, retry, deletion, and renaming remain intentionally absent from the library UI.
