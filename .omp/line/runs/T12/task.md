# T12 — Persist resumable stage outputs instead of recomputing bundles

status: queued · rework: 0 · created: 2026-08-31T00:17:10.757Z

## Spec

## Goal
Make `ClipPipeline.advance` restartable and retry-safe at every expensive boundary. Once a stage completes, persist its backing assets and typed result on the `ClipJob`, then save that checkpoint before invoking the next stage. A fresh worker/retry must load the latest successful checkpoint and continue without recomputing completed audio, transcript, highlights, clips, or text; delivery must consume those persisted outputs. This is the checkpoint/idempotency slice; I2 owns enqueueing, leases, and scheduler/worker orchestration.

## Acceptance criteria
1. **Checkpoint ordering is observable.** With a recording `JobStateStore` and fake stage services, assert the save/call order and persisted fields for every boundary:
   - `VIDEO_INGESTED` → audio extraction → save `AUDIO_EXTRACTED` with all `audio_batches` and durable asset URIs before transcription is called.
   - `AUDIO_EXTRACTED` → transcription → save `TRANSCRIBED` with `transcript_segments` before highlight selection is called.
   - `TRANSCRIBED` → highlight selection → save `HIGHLIGHTS_SELECTED` with `highlights` before any clip render is called.
   - `HIGHLIGHTS_SELECTED` → clip rendering → persist every rendered clip asset and save `CLIPS_RENDERED` with the complete `rendered_clips` tuple before the existing narration checkpoint, text generation, or delivery work can run.
   - `NARRATION_ATTACHED` → text generation → save `TEXT_OUTPUTS_GENERATED` with `full_text_output` and `highlight_text_outputs` before delivery is called.
   - `TEXT_OUTPUTS_GENERATED` → delivery → save `DELIVERED` with the `DeliveryManifest` before the completed job is returned.
2. **Persisted outputs are reused.** A retry/resume of a job that already has a successful checkpoint must skip the corresponding processor/service and use the saved result and asset IDs/URIs. In particular, advancing a valid `CLIPS_RENDERED` job must never call `render_clip` or replace its rendered clips; it only advances through the existing narration checkpoint and onward. Update the current regression test that seeds `CLIPS_RENDERED` with an empty tuple so it exercises a complete persisted clip set and asserts zero render calls.
3. **Failures resume from the last checkpoint.** Inject a deterministic one-time failure separately at audio extraction, transcription, highlight selection, clip rendering, text generation, and delivery. After each failure, a fresh pipeline/worker retry (or the minimal retry transition needed to reopen the job) must preserve the last successful checkpoint, rerun only the failed/incomplete stage, and finish `DELIVERED`; call counts prove no completed earlier stage runs twice, no saved clip is rerendered, and a delivery retry does not regenerate text. Failure details remain observable rather than being hidden by a no-op fallback.
4. **Checkpoint data survives process boundaries.** Reload the saved job through the real serialization/store seam and use a fresh pipeline instance plus the same durable `AssetStore`; all stage outputs referenced by the checkpoint remain addressable without worker-local temp files. Stable asset IDs make duplicate retry writes idempotent. Existing serialized jobs without any new retry metadata continue to decode with their current state/output fields.
5. Deterministic local/fake tests cover ordered state history and the final delivery manifest while making no network, OpenAI, ffmpeg, or scheduler calls; the implementation must remain compatible with I2's worker/lease/CAS orchestration rather than adding a second scheduler.

## Constraints
- Keep the named `WORKFLOW_STATES`, owner scoping, and delivery/serialization contracts intact unless a minimal retry/reopen change is required. Do not add a full scheduler, queue, lease system, or HTTP job-runner here; coordinate with I2 at the worker-facing retry boundary.
- Use the existing `JobStateStore` and `AssetStore` seams. A durable checkpoint must not rely solely on process-local memory or an ephemeral `file://` temp path; adapt extraction/loading only as needed to make persisted audio batches usable after a worker restart.
- Make stage operations idempotent and safe for at-least-once worker retries. Preserve failure visibility and the latest successful output; do not silently mark incomplete output as complete.
- Do not redesign narration/TTS or platform selection. The current `NARRATION_ATTACHED` checkpoint remains the boundary after original clip rendering; this task only ensures rendered originals are saved and reused.
- Limit changes to the pipeline/domain/store/serialization seams and deterministic tests; avoid UI or unrelated media-quality work.

## Pointers
- `grand_wizard_backend/pipeline.py:97-188` — bundled extraction/transcription and clip rendering; single save occurs after downstream work, and `CLIPS_RENDERED` currently rerenders.
- `grand_wizard_backend/domain.py:8-31,254-300` — ordered states, output fields, and terminal failure behavior that must support resume.
- `grand_wizard_backend/ports.py:151-230,233-305` — stage request/result contracts and `JobStateStore`/`AssetStore` seams.
- `grand_wizard_backend/adapters.py:60-141,408-518,618-657,877-881,1143-1318` — local/Firebase stores, production audio/clip persistence, loaders, deterministic fakes, and delivery.
- `grand_wizard_backend/serialization.py:31-181` — complete job encoding/decoding for persisted checkpoints.
- `tests/test_foundation.py:151-348,633-646` — full workflow, concurrent render, and current `CLIPS_RENDERED` resume/store coverage.
- `tests/test_http_api.py:60-105,244-300` — persisted advance behavior and owner-scoped job routes if retry semantics remain HTTP-visible.
- `tests/test_production_media_pipeline.py:1-500` — production media adapter seams if durable audio/clip URIs change.
- `.omp/line/context/vision.md:11-53` — recoverable, repeatable production workflow and deterministic tests.

_Promoted from idea I4._

## Blast radius (predicted)

- grand_wizard_backend/pipeline.py
- grand_wizard_backend/domain.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/adapters.py
- grand_wizard_backend/serialization.py
- grand_wizard_backend/http_api.py
- tests/test_foundation.py
- tests/test_http_api.py
- tests/test_production_media_pipeline.py
