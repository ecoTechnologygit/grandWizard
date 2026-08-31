# T13 handoff

- Production `FfmpegMediaProcessor.render_clip` now re-encodes highlight cuts; do not reintroduce stream-copy clipping for selected highlights.
- `CLIP_TIMING_TOLERANCE_MS` is 40 ms and is enforced before asset upload.
- `RenderedClipAsset.timing_verification` is optional: production ffmpeg renders populate it, deterministic local media remains `None`.
- Timing offsets are signed relative to the requested source range; positive starts are late, negative ends are early.
- The regression fixture decodes with edit lists ignored to catch hidden keyframe pre-roll that normal playback may mask.
- `build_runtime_pipeline` accepts `ffmpeg_probe_runner` for deterministic injected production tests.
