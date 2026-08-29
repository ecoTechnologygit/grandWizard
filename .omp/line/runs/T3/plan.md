# T3 rework plan

## Goal
Fix review rework #1 by ensuring production Firebase runtime construction fails closed with a safe, explicit `RuntimeConfigurationError` before HTTP job handlers can degrade into generic job-processing failures when real Firebase clients are unavailable or not constructible.

## Approach
1. Inspect the existing T3 implementation in `grand_wizard_backend/pipeline.py`, `main.py`, and `tests/test_http_api.py` to confirm where production runtime construction validates settings and instantiates Firestore/Storage clients.
2. Move/extend production validation so `runtime_pipeline_factory` validates required production settings before invoking `firestore_client_factory` or `storage_bucket_factory`.
3. Wrap exceptions raised while constructing real Firestore/Storage clients in `RuntimeConfigurationError` with an explicit safe configuration message that does not include traceback details, secrets, credentials, project IDs from exception text, or low-level SDK errors.
4. Keep route behavior shared through the existing HTTP API error handling instead of adding route-specific special cases.
5. Add deterministic focused HTTP coverage that injects factories raising construction errors in production mode and asserts the shared route returns the safe runtime-configuration response.

## Files expected to touch
- `grand_wizard_backend/pipeline.py`
- `tests/test_http_api.py`
- `main.py` only if the production entry point needs a callsite adjustment after inspection
- `.omp/line/runs/T3/{plan,decision,handoff}.md`

## Focused test plan
- Run the existing focused HTTP API tests covering T3 routes after adding the new regression test.
- If a narrower test selector is available, first run the new production failure test directly, then run `tests/test_http_api.py` to check no regression to the shared routes touched by this change.
