# T20 plan

## Approach
- Extend backend domain/port/serialization contracts with owner-private caption template records, selected-template job requests, caption outputs, and backward-compatible defaults.
- Add local and Firebase persistence APIs for caption templates, owner-scoped CRUD routes, validation, and owner-gated selected-template resolution during job creation/advancement/text generation.
- Keep caption-only scope: template IDs influence caption prompt text only; source clips, rendered clips, timing, delivery URLs, and rendering stay unchanged.
- Update the dependency-free website Settings area to load persisted templates, create/edit/delete them, select one or more for jobs, and render generated captions beside each clip/download unit.
- Add focused backend and website tests covering CRUD, validation/auth isolation, job selected-template contract, template-driven text generation, delivery serialization, backward compatibility, no-template default behavior, and result pairing.

## Files expected to touch
- `grand_wizard_backend/domain.py`
- `grand_wizard_backend/ports.py`
- `grand_wizard_backend/platforms.py`
- `grand_wizard_backend/pipeline.py`
- `grand_wizard_backend/adapters.py`
- `grand_wizard_backend/serialization.py`
- `grand_wizard_backend/http_api.py`
- `web/index.html`
- `web/app.js`
- `web/styles.css`
- `web/app.test.js`
- `tests/test_http_api.py`
- `tests/test_foundation.py`

## Focused test plan
- Run targeted Python tests in `tests/test_http_api.py` and `tests/test_foundation.py` for new/changed template and caption-generation behavior only.
- Run `node web/app.test.js` for dependency-free website contract tests.
