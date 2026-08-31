# T13 plan

## Approach
- Add a named `CLIP_TIMING_TOLERANCE_MS = 40` contract and a structured render timing verification dataclass in `grand_wizard_backend/domain.py`.
- Change `FfmpegMediaProcessor.render_clip` to accurate trim on the requested source timeline by decoding from the input start, using output-side trim duration, re-encoding video/audio, preserving optional source streams, and avoiding stream copy for highlight clips.
- After ffmpeg render succeeds and before any upload/asset return, run `ffprobe` packet/frame JSON via the same injected executable path/runner conventions; compute signed source-relative boundary offsets, duration error, A/V boundary skew, and stream-duration mismatch; fail closed on malformed probe data or values outside 40 ms.
- Keep deterministic/local processors from claiming timing verification by leaving the new timing field `None` unless a real production probe has succeeded.
- Extend serialization decode to round-trip new timing metadata with backward-compatible missing-field handling.
- Add a real-media regression in `tests/test_production_media_pipeline.py` that generates a fixed-rate audio+video fixture with sparse GOPs, renders a non-keyframe highlight, decodes/probes the output, and asserts timing/source metadata invariants. Update existing recording-runner assertions to expect re-encode/probe command shape without requiring real media.

## Files to touch
- `grand_wizard_backend/domain.py`
- `grand_wizard_backend/adapters.py`
- `grand_wizard_backend/serialization.py`
- `tests/test_production_media_pipeline.py`
- Run artifacts under `.omp/line/runs/T13/`

## Focused test plan
- Run the focused production media test module/class after implementation: `python -m unittest tests.test_production_media_pipeline.FfmpegMediaProcessorTests`.
- If serialization coverage is added outside that class, run only the corresponding focused test method/class.
