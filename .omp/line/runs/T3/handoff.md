# T3 landing conflict handoff

- `line/T3` is rebased on `main` at `74e6ce2`; future landing should not replay the old `.env.example` conflict.
- `.env.example` intentionally lists deploy-safe `GRAND_WIZARD_FIREBASE_*` defaults first and optional `FIREBASE_*` fallback names second.
- `RuntimeSettings.from_env(...)` prefers `GRAND_WIZARD_FIREBASE_*` values and falls back to non-empty `FIREBASE_*` values.
- `main.api` must keep `invoker="public"`; owner-only protection remains in shared route auth for non-health endpoints.
- T3 job API behavior still lives in `route(...)`, `make_handler(...)`, and `runtime_pipeline_factory(...)`; do not fork Firebase-only job routes.
- Production runtime creation still fails closed when owner auth, Firebase config, or Firebase clients are missing/unconstructible.
- Focused verification after rebase: `python3 -m unittest tests.test_http_api` and the two Firebase alias settings tests passed.
