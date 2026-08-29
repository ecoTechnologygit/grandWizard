# Handoff

- `POST /uploads` is owner-authenticated in the shared router; `/health` remains unauthenticated.
- Local upload sessions return deterministic `local://uploads/...` PUT instructions and no bytes are stored or proxied.
- Production upload sessions use Firebase Storage blob `create_resumable_upload_session(...)` through an injected bucket factory.
- Upload object paths are sanitized under `uploads/{owner_id}/...`; callers never provide storage paths directly.
- Use the returned `source_uri` as the `source_uri` field on `POST /jobs`; jobs still require known positive `duration_ms`.
- Safe upload errors are `400` for malformed/invalid requests and `503` for runtime/Firebase configuration failures.
