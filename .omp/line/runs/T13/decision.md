# T13 decision

Accurate production clipping now decodes from the requested source timeline and re-encodes the selected video/audio streams instead of combining input-side `-ss` with stream copy. The ffmpeg command keeps optional source streams with `-map 0:v:0?` / `-map 0:a:0?`, uses output-side `-ss` and `-t`, resets output PTS with `setpts`/`asetpts`, encodes video with H.264 and audio with AAC, and keeps the asset metadata source range unchanged.

The render path verifies timing before upload by decoding ffmpeg `framehash` probes for video and audio. `framehash` is used instead of `ffprobe` because the deployed dependency injects a bundled ffmpeg executable but not a bundled ffprobe binary. The verification records signed boundary offsets relative to the requested range, measured duration and duration offset, A/V boundary skew, stream-duration mismatch, the 40 ms tolerance, and the verified outcome. Any malformed probe, missing media stream set, or out-of-tolerance value raises before `put_file`, so failed renders cannot be uploaded or returned.

`RenderedClipAsset` owns the optional timing verification contract so Firebase/delivery serialization exposes production measurements while deterministic local adapters remain valid with `timing_verification=None`; persisted assets without the new field still decode as before.

Rejected alternatives:
- Keep stream copy and trust edit lists: deterministic probes can show hidden pre-roll when edit lists are ignored, and this preserves the keyframe-snap failure mode.
- Round highlight boundaries to keyframes: violates timestamp correctness and would rewrite the selected source range.
- Require ffprobe: `imageio-ffmpeg` supplies ffmpeg only in this environment, so an ffmpeg packet/frame probe keeps CI and production injection aligned.
