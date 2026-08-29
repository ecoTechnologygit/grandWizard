# T7 — Wire OpenAI and ffmpeg production media pipeline

status: queued · rework: 0 · created: 2026-08-29T06:43:11.902Z

## Spec

# Goal
Replace the production deterministic media pipeline with a real production path that downloads uploaded Firebase Storage video sources, extracts timestamp-preserving audio batches, transcribes them with OpenAI Whisper-compatible transcription, uses OpenAI structured text output to select highlight ranges and generate platform copy, synthesizes narration through OpenAI speech, renders highlighted clips with ffmpeg, attaches narration, and stores the resulting artifacts back in Firebase Storage.

# Acceptance criteria
- Production runtime requires `OPENAI_API_KEY` before running non-sample jobs that need real transcription/text/narration; missing key fails closed with a safe runtime configuration error rather than silently using deterministic services.
- Local/default runtime remains deterministic and credential-free for `make test`, `make smoke`, and local development.
- Add runtime setting(s) for the OpenAI text/highlight model without committing secrets; update `.env.example` only with non-secret placeholders.
- Add deploy/runtime dependencies needed for OpenAI SDK usage and ffmpeg execution in Firebase Functions.
- Add a Firebase Storage media source loader that can fetch uploaded `gs://<configured bucket>/...` source videos and rejects unsupported/non-owner/out-of-bucket sources safely.
- Add an ffmpeg-backed media processor that writes temporary files under the runtime temp directory, extracts audio in deterministic batches, cuts clips using selected timestamp ranges, and muxes/attaches narration without holding avoidable duplicate full-video byte copies in memory.
- Preserve timestamp invariants: Whisper segment offsets are shifted by batch start, selected highlights must stay within the source range, and rendered clip metadata must match highlight ranges.
- Add an OpenAI highlight/text generator using the Responses API with a strict JSON-shaped contract for highlights, full transcript summary, and per-platform copy; validate returned ranges, platform ids, captions, and referenced segment ids before mutating job state.
- Keep existing platform registry extensibility: adding a platform remains config/prompt-driven, not hardcoded branches.
- Keep OpenAI speech narration optional only through explicit config if needed; do not fake narration in production when OpenAI is configured but speech fails.
- Add focused deterministic unit tests with fake OpenAI client/storage/ffmpeg runner covering transcription payloads, batch offset timestamp math, highlight JSON validation, invalid model output safety, production component selection, and safe failure payloads with no API key/token leakage.
- Update repo-map and decision log only for reusable decisions.

# Constraints
- Do not run real OpenAI calls in tests.
- Do not commit API keys, owner tokens, generated media, or service account files.
- Do not proxy upload bytes through browser/backend routes; keep direct upload design.
- Do not implement download URLs in this task; delivery may still return artifact URIs until the next task.
- Do not weaken owner authentication or Firebase fail-closed behavior.
- Prefer source-level fixes and explicit validation over broad exception swallowing.

# Pointers
- OpenAI docs checked: `POST /audio/transcriptions` supports `verbose_json` with `timestamp_granularities=["segment"]`; `POST /audio/speech` returns audio bytes/stream; `POST /responses` supports JSON/structured outputs.
- Existing adapters: `grand_wizard_backend/adapters.py` already has `OpenAIWhisperTranscriptionService` and `OpenAITtsNarrationService` boundaries but production pipeline still builds deterministic services.
- Pipeline wiring: `grand_wizard_backend/pipeline.py`
- Runtime settings: `grand_wizard_backend/settings.py`, `.env.example`
- Storage adapters: `FirebaseAssetStore`, `FirebaseRawVideoUploadSessionCreator`
- Platform config: `grand_wizard_backend/platforms.py`
- Tests: `tests/test_foundation.py`, `tests/test_http_api.py`, add focused tests if needed.

## Blast radius (predicted)

- grand_wizard_backend
- tests
- .env.example
- requirements.txt
- pyproject.toml
- .omp/line/context/repo-map.md
- .omp/line/context/decisions.md
