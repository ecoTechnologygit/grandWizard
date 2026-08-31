# T13 — Cut clips with timestamp-accurate ffmpeg verification

status: queued · rework: 0 · created: 2026-08-31T00:17:13.713Z

## Spec

## Goal
Make the production `FfmpegMediaProcessor.render_clip` path cut each selected `HighlightRange.source_range` on the source timeline, instead of silently snapping to an earlier keyframe through input-side `-ss` plus stream copy. Use an accurate-seek/re-encode or equivalent production strategy, probe the emitted media before upload, and fail closed when its measured timing is outside the agreed tolerance. Preserve the exact highlight range used by transcript, captions, delivery metadata, and `RenderedClipAsset.source_range`; the clip’s original audio and video must remain synchronized.

## Acceptance criteria
1. Define and use a named `CLIP_TIMING_TOLERANCE_MS` of **40 ms**. For a clip with both streams, the measured source-relative start and end errors for video and audio are each at most 40 ms from the requested highlight start/end, and the measured output duration differs from `TimestampRange.duration_ms` by at most 40 ms. A keyframe-sized snap (the fixture’s 350 ms error) must fail.
2. Probe every production render after ffmpeg succeeds (ffprobe JSON or an equivalent injected ffmpeg packet/frame probe). The verification result records, with explicit signed semantics relative to the requested range, the measured duration, video/audio boundary offsets, maximum audio-video boundary skew, tolerance, and a `verified` outcome; a failed/malformed probe or a value outside tolerance raises a clear render error and does not upload/return the clip. If this timing result is part of the asset contract, expose it through `RenderedClipAsset` and its serialized delivery payload; keep local deterministic adapters/tests valid without pretending their byte payloads were media-verified.
3. Add a deterministic real-media regression fixture in `tests/test_production_media_pipeline.py`, generated in a temporary directory with the bundled/injected ffmpeg tooling and no network or wall-clock inputs. The source must have a fixed frame/sample rate, audio plus video, deliberately sparse keyframes (for example a 2 s GOP), and machine-checkable frame/audio markers. Render a highlight whose start and end are between keyframes (for example 2,350–6,650 ms), then probe/decode the result and assert the 40 ms start/end, duration, and audio/video-sync bounds. The test must fail against the current input-side `-ss`/`-c copy` behavior rather than merely asserting command tokens or requested metadata.
4. Keep source-time metadata immutable through the pipeline: `RenderedClipAsset.source_range` equals `HighlightRange.source_range` exactly; transcript segment ranges, selected highlight `source_segment_ids`, caption ranges, serialized job/delivery payloads, and any measured timing metadata do not get shifted into clip-relative time or rewritten to hide a boundary error. Add regression assertions covering this end-to-end relationship.
5. Retain original source audio/video tracks in the production clip (unless the source lacks one), and verify no cumulative A/V drift: measured audio/video start and end skew and stream-duration mismatch are bounded by `CLIP_TIMING_TOLERANCE_MS`. Existing command-recording tests may remain for argument shape, but accuracy coverage must execute/probe real media.

## Constraints
- Scope only production highlight clipping and its timing verification; do not change manual editing, highlight selection, transcript generation/offset math, caption wording, upload authorization, or narration behavior.
- Prefer accurate output-side seeking with boundary re-encoding (or an equally proven strategy) over stream-copy shortcuts; do not weaken the tolerance or round requested ranges to keyframes to make tests pass.
- Keep verification deterministic and bounded for CI: temporary generated fixtures, fixed codec/format parameters, no network services, no real uploaded assets, and no tests that silently skip the accuracy assertion when ffmpeg/probe tooling is unavailable. Reuse the existing `imageio-ffmpeg` production executable resolution/injection and runner conventions.
- Preserve existing owner/storage/error contracts and existing requested `source_range` serialization. Any new timing fields need deterministic encode/decode coverage and clear backward-compatibility handling for persisted assets.

## Pointers
- `grand_wizard_backend/adapters.py:408-518` — `FfmpegMediaProcessor.render_clip`; current input-side `-ss`, `-t`, `-c copy`, upload, and `RenderedClipAsset` construction.
- `grand_wizard_backend/adapters.py:1135-1204` — timestamp formatting and deterministic local media adapter that must not claim real-media verification.
- `grand_wizard_backend/pipeline.py:175-184,221-249,369-374` — render call path and bundled `imageio-ffmpeg` executable resolution.
- `grand_wizard_backend/domain.py:77-113,139-176` — `TimestampRange`, `HighlightRange`, and `RenderedClipAsset` contracts.
- `grand_wizard_backend/serialization.py:31-46,113-127` — dataclass serialization and rendered-asset decode path if timing metadata is persisted.
- `tests/test_production_media_pipeline.py:102-157,158-230` — current fake-runner render assertions, long-ID coverage, and range validation to extend with real non-keyframe fixture/probe checks.
- `.omp/line/context/vision.md:38-56` — timestamp-correctness and post-ready output pillars.
- `requirements.txt:1-5` — deployed `imageio-ffmpeg` dependency.

_Promoted from idea I5._

## Blast radius (predicted)

- grand_wizard_backend/adapters.py
- grand_wizard_backend/domain.py
- grand_wizard_backend/serialization.py
- grand_wizard_backend/pipeline.py
- tests/test_production_media_pipeline.py
- tests/test_foundation.py
- tests/test_http_api.py
