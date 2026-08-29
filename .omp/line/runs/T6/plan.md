# T6 plan

## Approach
- Add an optional request-context field on `RawVideoUploadSessionRequest` for a sanitized browser `Origin` header, without accepting `origin` in the `/uploads` JSON body.
- Extract and validate the HTTP `Origin` header in `route()` only for `POST /uploads`, keeping health/auth behavior unchanged.
- Pass a valid origin to Firebase Storage `create_resumable_upload_session(..., origin=...)` and omit it when absent or unsafe.
- Keep the local upload-session adapter deterministic and credential-free by ignoring the context field.

## Files to touch
- `grand_wizard_backend/ports.py`
- `grand_wizard_backend/http_api.py`
- `grand_wizard_backend/adapters.py`
- `tests/test_http_api.py`
- Run artifacts in `.omp/line/runs/T6/`

## Focused test plan
- Run targeted `unittest` cases in `tests.test_http_api` covering local upload compatibility, Firebase origin propagation, invalid-origin safety, and safe configuration errors.
