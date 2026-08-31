# T19 plan

## Approach
- Keep the static, dependency-free website client and existing backend request flow intact.
- Restructure the browser UI into hash-addressable page-like views: Current job, Previous clips, and Settings, so Firebase Hosting fallback continues to serve the same `index.html` and deep links resolve client-side.
- Move backend URL, owner token/access pass, owner id, and local config controls to Settings; keep only concise setup prompts on workflow/library pages.
- Rework delivered result rendering so clip/source/platform asset download actions appear in the same card/row as their matching captions, descriptions, and platform text while preserving transcript/summary/full metadata download affordances.
- Refresh CSS toward a minimal premium private-operator workspace: restrained palette, stronger spacing/type hierarchy, fewer panels, polished empty/loading/error states, and accessible navigation/focus states.
- Update dependency-free browser contract tests around view navigation, settings persistence and prompts, current workflow success/failure, previous-results separation, and clip/download-to-text pairing.

## Files to touch
- `web/index.html`
- `web/app.js`
- `web/styles.css`
- `web/app.test.js`
- `.omp/line/runs/T19/{plan.md,decision.md,handoff.md}`

## Focused test plan
- Run `make web-test` from the T19 worktree after implementation.
- If failures are narrow, rerun `node web/app.test.js` while fixing the website contract.
