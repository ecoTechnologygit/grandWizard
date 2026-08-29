# T3 landing conflict rework plan

## Goal
Resolve the T3 landing conflict caused by newer main changes to deployment environment defaults while preserving the approved T3 job API behavior and the deployed Firebase-safe env alias/public invoker work.

## Approach
1. Inspect the T3 worktree git state and compare `.env.example` against the current main version to identify the conflicting env template changes.
2. Inspect the approved T3 route/API implementation and focused tests to confirm no job API behavior is lost while resolving the env template.
3. Apply the minimal conflict-resolution change in the worktree: keep the T3 job API implementation intact and update `.env.example` so it contains both Firebase-safe aliases (`GRAND_WIZARD_FIREBASE_PROJECT_ID`, `GRAND_WIZARD_FIREBASE_STORAGE_BUCKET`) and the `grand-wizard-ai-clipper` defaults from main.
4. If any additional conflicts or stale callsites are discovered during comparison, resolve only those required to preserve both behaviors.

## Files expected to touch
- `.env.example`
- `.omp/line/runs/T3/plan.md`
- `.omp/line/runs/T3/decision.md`
- `.omp/line/runs/T3/handoff.md`

## Focused test plan
- Run the T3-focused HTTP API route tests after the resolution (`python -m unittest tests.test_http_api`).
- Run any narrower route selector first if inspection identifies a specific conflict-sensitive test.
