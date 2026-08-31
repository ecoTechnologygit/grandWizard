# Plan

## Approach
- Confirm the existing web console timeline, `STEP_ORDER`, progress callback contract, and focused tests around the upload/create/process/delivery workflow.
- Add the missing visible `job-process` timeline row in `web/index.html` between `job-create` and `delivery-fetch`, leaving the surrounding rows and labels unchanged.
- Extend `web/app.test.js` with focused coverage for the timeline order, successful processing active/done sequencing, delivery-fetch ordering, and processing failure attribution/error rendering.
- Avoid backend/API, progress protocol, polling semantics, CSS, or UI redesign changes.

## Files expected to touch
- `web/index.html`
- `web/app.test.js`
- Run artifacts in `.omp/line/runs/T17/`

## Focused test plan
- Run `node web/app.test.js` from the worktree (same as `make web-test`) after the changes.
- The tests should prove upload session, direct upload, job creation, processing, delivery fetch, and final result behavior still work, and that processing failures stop before delivery fetch.
