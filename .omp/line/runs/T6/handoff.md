# T6 handoff

- `/uploads` reads `Origin` only from HTTP headers; the JSON payload still does not accept `origin`.
- `RawVideoUploadSessionRequest.browser_origin` is server context for upload-session creators, not response data.
- Firebase upload sessions pass `origin=` only after strict serialized-origin validation.
- Missing or malformed origins are omitted so CLI/local upload sessions remain deterministic.
- Upload-session errors intentionally return generic payloads; do not include signed URLs, credentials, tokens, or tracebacks.
