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

## Rework approach
- Add local HTTP server verb handlers for `PUT` and `DELETE` that use the same authenticated `route()` path and body/header plumbing as existing `GET`/`POST`.
- Add a focused local-server regression in `tests/test_http_api.py` that exercises caption-template create/update/delete through `HTTPConnection`, proving the website's `PUT`/`DELETE` calls are reachable when pointed at `grand_wizard_backend.server`.
- Keep the original caption-template storage, selection, delivery, and default no-template contracts unchanged.

## Rework focused test plan
- Run the new local-server caption-template test directly.
- Re-run the focused caption-template CRUD/owner isolation and selected-template job/delivery tests touched by T20.
- Re-run the dependency-free website contract tests to verify Settings CRUD/select behavior remains intact.

## Rework 2 approach
- Fix job creation owner scoping at the HTTP boundary so authenticated requests cannot submit a different payload `owner_id` and reach selected-template resolution.
- Add a backend regression proving a RuntimeSettings owner cannot create a job using another owner's existing template ID and that the error does not leak the foreign template prompt/snapshot.
- Expand the Settings UI test to drive edit/update and delete through rendered controls, asserting backend `PUT`/`DELETE`, refreshed template list/selection state, and safe UI error recovery.

## Rework 2 focused test plan
- Run the targeted backend HTTP API regression(s) for wrong-owner selected-template creation.
- Run `node web/app.test.js` to cover Settings template CRUD/select UX through the dependency-free UI path.
