# T15 plan

## Approach
- Extend the existing `FullTextOutputArtifact` domain and serialization contract with an additive nullable `download_url` field while preserving the backend-only storage `uri`.
- Trace every JSON sidecar persistence path in production/OpenAI and deterministic/local adapters and derive the browser URL only through the `AssetStore.download_url` boundary, treating any missing/unsupported/failing URL as non-fatal `None`.
- Preserve owner-scoped state/delivery/result routing and existing browser URL policy; do not add endpoints or expose raw storage URIs.
- Update the web result card to render a safe JSON sidecar download action only for browser-readable `download_url`, with an unavailable disabled state otherwise and no `uri` fallback.

## Files expected to touch
- `grand_wizard_backend/domain.py`
- `grand_wizard_backend/serialization.py`
- `grand_wizard_backend/adapters.py`
- `grand_wizard_backend/http_api.py` if API/browser-readable filtering needs adjustment
- `tests/test_production_media_pipeline.py`
- `tests/test_http_api.py`
- `web/app.js`
- `web/app.test.js`

## Focused test plan
- Run the specific backend unittest files touched: `python3 -m unittest tests.test_production_media_pipeline tests.test_http_api`.
- Run the dependency-free web contract tests: `node web/app.test.js`.
