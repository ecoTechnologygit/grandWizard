# T13 rework plan

## Approach
- Keep all work inside `/Users/nahomamanuel/grandWizard/.omp/line/worktrees/T13` on branch `line/T13`.
- Inspect the existing T13 implementation in `grand_wizard_backend/adapters.py` and its focused production media tests to understand current render verification and fixtures.
- Fix reviewer must-fix #1 at the production verification source: make render verification measure output boundaries against source timeline/content rather than the reset output timeline, with signed offsets preserving pre-roll/edit-list behavior and failing the known 350 ms keyframe snap before upload.
- Fix reviewer must-fix #2 by determining the source stream set, requiring every retained source stream to exist in the rendered output, and failing closed with a clear render error if expected audio/video is missing.
- Preserve original T13 acceptance criteria: 40 ms tolerance, post-ffmpeg probe before upload, malformed probe fail-closed behavior, immutable source-time metadata, retained audio/video tracks, and serialization/delivery compatibility.

## Files expected to touch
- `grand_wizard_backend/adapters.py`
- `tests/test_production_media_pipeline.py`
- Run artifacts: `.omp/line/runs/T13/{plan,decision,handoff}.md`

## Focused test plan
- Run focused production media tests covering T13 render verification and serialization/delivery contracts.
- Add/adjust regression tests so a keyframe-snapped render fails through the production verification path before upload and a both-stream source losing one expected stream does not upload or return a clip.
- Run only the touched focused test module/test selections, not project-wide suites.
