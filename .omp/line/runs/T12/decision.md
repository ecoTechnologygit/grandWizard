# Decision

## Chosen approach
- Changed `ClipPipeline.advance` to advance exactly one expensive workflow boundary per call and save immediately after each successful boundary: video ingest, audio extraction, transcription, highlight selection, clip rendering, narration checkpoint, text generation, and delivery.
- Kept the existing `CLIPS_RENDERED -> NARRATION_ATTACHED` narration checkpoint but made it a reuse-only checkpoint: a valid persisted rendered-clip tuple is verified and carried forward instead of rerendered.
- Added `ClipJob.reopen_after_failure()` and made `advance()` reopen a failed job to its latest successful workflow checkpoint before retrying. The failed event and `failure_reason` remain in job history/output for observability.
- Made ffmpeg audio extraction persist batches through `AssetStore` using stable audio asset IDs, and added `AssetStore.get_bytes()` so production transcription can reload durable audio by asset ID instead of depending on worker-local `file://` temp paths.
- Reworked the landing conflict by keeping T11's opaque generated job/source IDs and safe filename normalization while preserving T12's durable `AssetStore` audio reload seam for production transcription.

## Tradeoffs
- One-boundary-per-advance is slower per complete `run()` by a few extra store loads/saves, but makes checkpoint ordering explicit and gives I2's future worker/lease/CAS orchestration a natural idempotent retry seam without adding a scheduler here.
- Failed jobs can be retried by calling `advance()` again; retaining `failure_reason` on the eventually delivered job preserves failure visibility but means clients may see historical failure detail on a recovered job.
- Partial clip writes that fail before `CLIPS_RENDERED` is saved are allowed to be retried with the same stable asset IDs; only complete saved clip checkpoints are treated as reusable.

## Alternatives rejected
- Keeping the previous bundled extraction/transcription and clip-render/narration transitions was rejected because failures after a successful expensive boundary lost the checkpoint and forced recomputation.
- Rerendering empty or incomplete `CLIPS_RENDERED` jobs was rejected because it hides corrupted checkpoints and breaks at-least-once idempotency; incomplete persisted clips now fail visibly.
- Adding retry metadata tables, queues, leases, or HTTP job-runner behavior was rejected as out of scope for T12 and reserved for I2 orchestration.
