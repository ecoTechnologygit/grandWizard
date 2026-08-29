# T6 decision

## Decision
Propagate the browser `Origin` header as server-side request context by adding an optional `browser_origin` field to `RawVideoUploadSessionRequest`. The `/uploads` JSON body contract remains unchanged: `origin` is still rejected as an unsupported payload field.

## Why
Google Cloud Storage uses the origin supplied at resumable-session creation time to make later browser direct-upload responses CORS-readable. The backend already creates the resumable session; therefore the safe place to attach this context is the server-side route layer, not the client body.

## Safety
Only HTTP/HTTPS serialized origins with scheme, host, optional valid port, and no path/query/fragment/userinfo are forwarded. Missing or malformed origins are omitted, preserving CLI/local callers and avoiding header-derived data in responses. Unexpected upload-session exceptions still return the existing generic 500 payload.

## Alternatives rejected
- Accepting `origin` in `/uploads` JSON: rejected because it changes the body contract and trusts client-supplied payload data instead of HTTP request context.
- Proxying media through Functions: rejected by the card and by the existing direct-to-Storage upload design.
- Reflecting the origin in API responses: unnecessary for GCS session creation and would expand exposure of request-derived data.
