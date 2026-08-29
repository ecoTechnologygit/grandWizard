# T3 landing conflict decision

Resolve the landing conflict by rebasing `line/T3` onto current `main` and preserving both sides of the deployment/runtime contract: the approved T3 shared job API and production fail-closed behavior, plus main's Firebase deployment fixes.

## Why
- The conflict was in `.env.example`, where T3 documented uploaded-video job routing and production Firebase fail-closed requirements while main switched deploy-safe Firebase identifiers to `GRAND_WIZARD_FIREBASE_PROJECT_ID` / `GRAND_WIZARD_FIREBASE_STORAGE_BUCKET` with `grand-wizard-ai-clipper` defaults.
- Keeping the alias defaults in `.env.example` matches Firebase Functions deploy constraints because `FIREBASE_*` keys are reserved in deploy env files.
- Keeping the empty `FIREBASE_PROJECT_ID` / `FIREBASE_STORAGE_BUCKET` lines as optional non-Firebase aliases preserves local/non-managed runtime ergonomics without changing the preferred deployed configuration.
- Keeping `main.api` with `invoker="public"` preserves public function invocation while owner-token auth remains enforced by the shared router for non-health routes.
- Keeping `runtime_pipeline_factory(...)` and the T3 route tests intact preserves the approved fail-closed production job API behavior: production requires owner auth and Firebase config/clients and returns safe 503 payloads on runtime configuration failure.

## Tradeoffs
- The resolved env template contains both deploy-safe and reserved Firebase variable names. This is intentionally explicit rather than minimal so future local/non-Firebase users see the fallback names without accidentally relying on them for Firebase Functions deploy env files.
- A focused settings regression test was kept for alias precedence in addition to main's alias-readiness test; this is a small guard against regressing the deployed alias behavior during future route/runtime changes.

## Alternatives rejected
- Taking only T3's `.env.example` side would remove the deployed Firebase-safe aliases/defaults and recreate the landing conflict.
- Taking only main's `.env.example` side would drop the approved T3 job API guidance and production fail-closed note.
- Removing `invoker="public"` from `main.api` would undo the current deployed-cloud fix even though owner-only access remains enforced at the HTTP route layer.
