# T5 plan

## Approach
- Add a dependency-free static Firebase Hosting console under a dedicated web asset directory.
- Preserve the existing Functions config in `firebase.json` while adding hosting rewrites/ignore rules for the static console.
- Implement a private media-ops interface in vanilla HTML/CSS/JS: local backend URL/token storage, video metadata capture with manual duration fallback, upload session creation, direct resumable upload, job creation, delivery fetch, safe error rendering, and delivery/metadata output panels.
- Keep secrets only in browser localStorage at runtime; do not commit tokens or generated secret-bearing files.
- Add deterministic asset/API-contract tests that exercise the JavaScript in a DOM/network shim without browser automation.
- Update repo-map and command metadata for hosting build/deploy discovery.

## Files to touch
- `firebase.json`
- `pyproject.toml` and/or `Makefile` command metadata if needed
- `web/` static browser app assets and focused smoke test
- `.omp/line/context/repo-map.md`
- `.omp/line/runs/T5/{plan,decision,handoff}.md`

## Test plan
- Run a focused deterministic static-console smoke test that verifies local settings persistence, metadata/manual duration behavior, API request contracts for `/uploads`, direct upload, `/jobs`, `/delivery`, and safe error display.
- Run a focused config validation command for `firebase.json` to confirm Functions config remains parseable while hosting config points at the static app.
