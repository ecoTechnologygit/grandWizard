# Repo map

Entry points, key modules, where things live. Orchestrator: fill this on first run,
refresh when structure shifts. Keep under ~150 lines.

- `Makefile` — root commands: `make dev` starts the local backend, `make test` runs focused deterministic backend tests, `make web-test` runs the static console API-contract smoke, `make smoke` runs the local end-to-end pipeline once, `make emulate` starts Firebase Functions emulator, `make emulate-hosting` starts Functions + Hosting emulators, `make deploy` deploys Functions, and `make deploy-hosting` deploys the Firebase Hosting console.
- `pyproject.toml` — project metadata and discoverable command strings for dev/test/web-test/smoke/emulate/deploy hosting and Functions workflows.
- `firebase.json`, `.firebaserc`, and root `main.py` — Firebase Cloud Functions Python 2nd gen configuration, project alias (`grand-wizard-ai-clipper`), HTTP function entry point (`api`) that routes to the shared backend HTTP API, plus Firebase Hosting config serving the private static browser console from `web/`.
- `web/` — dependency-free Firebase Hosting browser console for owner-local backend URL/token storage, direct-to-Storage video upload via `POST /uploads`, job creation, delivery fetch, and post-ready delivery review.
- `requirements.txt` — deploy-time Firebase Functions/Admin dependencies plus OpenAI SDK and bundled ffmpeg executable support for production media jobs.
- `.env.example` — non-secret setup template for OpenAI/Firebase/runtime keys, OpenAI model names, and temp-dir config; real `.env*` files and service-account JSON are ignored.
- `grand_wizard_backend/domain.py` — typed media/job/transcript/highlight/rendered-asset/platform-text/caption-template/delivery contracts and workflow states.
- `grand_wizard_backend/ports.py` — concrete request/response types for HTTP job creation/delivery, caption-template management, and raw video upload sessions plus ports for Firebase state/storage, source loading, media processing, transcription, optional narration adapters, text generation, and delivery.
- `grand_wizard_backend/adapters.py` — deterministic local adapters for development/tests plus injected-client Firebase Firestore/Storage, caption-template stores, direct Storage upload-session, Firebase Storage source loading, ffmpeg temp-file media processing, OpenAI Whisper/Responses boundaries, and retained optional TTS/mux adapters.
- `grand_wizard_backend/platforms.py` — built-in platform prompt/caption registry used when jobs do not select owner-defined caption templates.
- `grand_wizard_backend/pipeline.py` — orchestrates ingest → audio batches → transcription → highlights → original-audio/video clipping → template/default caption text outputs → delivery and builds local/Firebase-shaped runtimes without local production fallback; production media jobs require OpenAI config and wire Firebase Storage downloads, OpenAI services, and ffmpeg.
- `grand_wizard_backend/server.py` and `grand_wizard_backend/__main__.py` — HTTP service entry point (`/health`, owner-authenticated `/uploads`, `/caption-templates`, `/jobs`, `/jobs/{job_id}`, `/jobs/{job_id}/delivery`, `/jobs/sample`) and CLI smoke path.
- `tests/test_foundation.py` — focused deterministic foundation tests covering workflow transitions, platform/template config extension, Firebase/OpenAI boundaries, Firebase entrypoint loading, runtime settings, and local HTTP startup.
- `tests/test_http_api.py` — focused deterministic owner-authenticated upload-session/caption-template/create/get/delivery route tests, safe error tests, auth enforcement, persistent local store coverage, and Firebase-shaped runtime selection.
- `tests/test_production_media_pipeline.py` — deterministic fake-client coverage for Firebase Storage source loading, ffmpeg temp-file batching/rendering/muxing, OpenAI transcription offset math, Responses JSON validation, and missing-key safe failures.
- `clients/ios/` — reserved integration root for the future private iPhone/TestFlight client.
