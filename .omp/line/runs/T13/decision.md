# T13 rework decision

## Decision
Render verification now determines the source stream set before rendering and verifies the rendered output against that source-derived contract after ffmpeg finishes and before upload.

For timing, the output container timeline is still probed for stream duration and skew, but signed boundary offsets are now source-relative. When a real ffmpeg binary is available, verification decodes the first emitted output content with edit lists ignored, matches it against the requested source timeline around the requested boundary, and records the matched source offset. End offsets are derived from that source-relative start plus the probed rendered stream duration. This catches a render whose output PTS was reset to zero after starting on the previous keyframe, because the first decoded output content matches the earlier source boundary even though the rendered duration and reset output PTS look valid.

## Tradeoffs
- Content boundary matching is intentionally narrow: it samples the start boundary plus probed durations instead of scanning the entire clip. That keeps verification bounded while covering the failure mode under review: source-relative start drift hidden by `setpts`/`asetpts` and duration-only probes.
- Video matching uses small grayscale boundary frames and audio matching uses low-rate mono correlation. This tolerates re-encoding differences while avoiding large decoded buffers.
- Fake unit probes fall back to timestamp probes when no runnable ffmpeg executable exists, preserving deterministic non-ffmpeg tests while real fixture regressions exercise the production verification path.

## Alternatives rejected
- Removing `setpts`/`asetpts` or preserving source PTS in the delivered MP4 would make verification easier but risks changing playback/container semantics beyond the task and reviewer scope.
- Trusting only output PTS plus duration was the rejected behavior: it cannot distinguish an accurate cut from a keyframe-snapped cut whose PTS was reset.
- Requiring exact frame hashes between source and output was rejected because production render re-encodes with lossy codecs, so decoded bytes need not match exactly.
