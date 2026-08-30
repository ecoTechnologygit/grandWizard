# T9 plan

## Approach
- Reuse persisted `clip_jobs`/job store data to add an owner-scoped delivered-job library endpoint instead of introducing a second results store.
- Extend backend ports/adapters/serialization only as needed to list delivered jobs newest-first and expose an original-source open/download link when storage can still provide one.
- Preserve existing owner token semantics for every new route and keep incomplete/cross-owner jobs hidden.
- Add static console library navigation that lists delivered jobs and reuses the existing delivery-detail renderer for reopened jobs, including source-video unavailable state.

## Files expected to touch
- `grand_wizard_backend/ports.py`
- `grand_wizard_backend/adapters.py`
- `grand_wizard_backend/serialization.py`
- `grand_wizard_backend/http_api.py`
- `web/index.html`
- `web/app.js`
- `web/styles.css`
- `tests/test_http_api.py`
- `web/app.test.js`

## Focused test plan
- Backend focused tests for delivered-only, newest-first, owner-scoped library listing and original source link availability/unavailability.
- Frontend focused tests for loading the previous-results view, selecting a delivered job, rendering existing delivery detail, and showing source-video unavailable without hiding other artifacts.
