# T13 handoff

- `FfmpegMediaProcessor.render_clip` probes the source stream set before rendering and fails after ffmpeg if any expected retained stream is absent from the output.
- Clip timing offsets in `ClipTimingVerification` are source-relative; output reset PTS is no longer trusted for start/end offsets.
- Real ffmpeg verification decodes boundary content with output edit lists ignored to catch hidden pre-roll/keyframe snaps before upload.
- Fake `ffmpeg-test` paths fall back to framehash timestamp probes so deterministic adapter unit tests remain lightweight.
- Focused coverage lives in `tests/test_production_media_pipeline.py::FfmpegMediaProcessorTests`.
