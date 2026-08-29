# T8 Plan

## Approach
- Inspect `OpenAIWhisperTranscriptionService.transcribe` and existing production media tests around Whisper offset mapping.
- Keep the OpenAI request payload and batching unchanged.
- Add a small source-level boundary-normalization helper in the transcription adapter that tolerates only tiny Whisper drift at the batch start/end, preserves persisted source-relative timestamp invariants, and rejects material escapes or non-positive durations after normalization.
- Extend focused deterministic tests using fake OpenAI clients only.

## Expected files to touch
- `grand_wizard_backend/adapters.py`
- `tests/test_production_media_pipeline.py`
- `.omp/line/runs/T8/{plan,decision,handoff}.md`

## Test plan
- Run focused pytest cases for OpenAI transcription mapping, boundary drift clamps, material escape rejection, and local deterministic smoke coverage already in touched tests.
- Do not run real OpenAI calls, project-wide suites, broad formatters, or unrelated linters.
