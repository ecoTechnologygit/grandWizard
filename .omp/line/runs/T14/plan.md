# T14 plan

## Approach
- Keep the change client-only in `web/app.js` and `web/index.html`.
- Treat backend `state: "failed"` as terminal in the browser workflow, preserving the delivered path and unknown-state behavior.
- Surface `failure_reason` through the existing sanitized text/error-card path without exposing tokens or unrelated payload fields.
- Add the missing `job-process` timeline item in the existing status markup.
- Extend dependency-free web contract tests for failed-after-advance, failed-before-advance, timeline/error-card state, safe failure text, blank fallback, and delivered success preservation.

## Files expected to touch
- `web/app.js`
- `web/index.html`
- `web/app.test.js`
- `.omp/line/runs/T14/{plan.md,decision.md,handoff.md}`

## Focused test plan
- Run the existing dependency-free web contract command (`make web-test`) or, if available and narrower, the direct web test runner invoked by that target.
- Ensure tests prove bounded failed-state handling: no recursive second advance and no delivered-only result fetch.
- Ensure delivered workflow remains green with one result fetch and done processing/delivery steps.
