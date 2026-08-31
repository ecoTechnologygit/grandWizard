# Handoff

- `ClipPipeline.advance()` now processes and saves one workflow boundary per call; callers should loop until `DELIVERED` as before.
- `POST /advance` on a failed job now reopens to the latest successful checkpoint and retries; `failure_reason` remains observable after recovery.
- `CLIPS_RENDERED` is a trusted checkpoint: persisted complete `rendered_clips` are reused, and incomplete clip tuples fail instead of rerendering.
- ffmpeg audio batches now persist through `AssetStore` with stable IDs and durable URIs; runtime transcription loads bytes from `AssetStore.get_bytes()`.
- After rebasing over T11, `pipeline.py` must import both `safe_filename` and `audio_batch_asset_loader`; production transcription should stay on `audio_batch_asset_loader(asset_store)`.
- Do not add a second scheduler/queue here; I2 should build leases/workers around these checkpoint save/retry seams.
