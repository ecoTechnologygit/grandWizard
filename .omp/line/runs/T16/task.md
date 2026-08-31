# T16 — Minimal native Swift iOS owner client

## Goal
Deliver a minimal native Swift iOS client that can be installed through TestFlight for the one configured owner. The client must reuse the existing private workflow end to end: import the owner access pass, select a local video, create an upload session, stream the file to the returned storage instructions, create a clip job, advance it through the existing job contract, and show the resulting state and delivery links. This is a client on the current contract, not a backend/API redesign.

## Acceptance criteria
- Owner access pass and secure storage: support plain token, `gw:<value>`, URL `#gw=<value>`, and base64url JSON envelope aliases; store/restore/replace/clear token in Keychain; keep token out of display/logs; block missing/invalid passes with auth error.
- Local video selection and metadata: system Files/Photos picker path, reject missing/non-video/unreadable files, derive filename, video content type, positive byte size and duration milliseconds, and stream from local/security-scoped file without reading whole file.
- Upload-session request: `POST <backend>/uploads` bearer JSON with exactly `owner_id`, `filename`, `content_type`, `byte_size`, and `duration_ms`; accept only 201 with `source_uri` and complete upload instructions; safe stage/status errors.
- Direct storage upload: stream bytes to returned `upload.url` using returned method and every returned header verbatim; no backend bearer/JSON headers; no hard-coded PUT; continue only on 2xx.
- Job creation and processing: after upload, `POST <backend>/jobs` using existing fields, then `POST /jobs/{job_id}/advance` with `platform_ids: []` and `platform_config_selection: "default"` until `delivered` or `failed`; UI renders job id/state history/failure reason.
- Delivery links and result display: fetch exactly `GET /jobs/{job_id}/result?owner_id=<owner-id>`; render manifest, clip asset download links, transcript/summary, captions, and source unavailable reason without fabricating links.
- Safe failures: auth, 401/403, metadata, upload-session, direct-upload, job-create, job-process, delivery-fetch, malformed-response, timeout, and network failures are stage/status surfaced without raw traces, tokens, or signed URLs.
- Contract verification: deterministic iOS/client tests with mocked transport/storage for storage and workflow contracts; exercise matching backend route/upload-session fixtures in `tests/test_http_api.py`; if Xcode tests cannot run, provide documented simulator smoke plus backend contract result.

## Constraints
One private owner/iPhone client; no registration/public accounts/multi-tenancy/billing/push/Firebase client SDK/backend redesign/social posting/unrelated screens. Treat backend DTOs/routes as fixed. Prefer native Swift, URLSession file streaming, AVFoundation metadata, system pickers, and Keychain. Keep bearer only on backend requests and signed upload URLs ephemeral. Build for simulator/TestFlight with signing values outside this task.
