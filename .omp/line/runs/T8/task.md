# T8 — Clamp small Whisper timestamp boundary drift

status: queued · rework: 0 · created: 2026-08-29T07:12:01.704Z

## Spec

# Goal
Fix the live OpenAI transcription failure where Whisper returned a segment timestamp slightly outside an extracted audio batch, causing `clip job creation: invalid request: Whisper segment timestamp escaped its audio batch range`.

# Acceptance criteria
- `OpenAIWhisperTranscriptionService` preserves the strict invariant that persisted transcript segment ranges stay inside their audio batch/source range.
- Small Whisper boundary drift at the start or end of a batch is clamped to the batch boundary instead of failing the job.
- Material timestamp escapes still fail safely; do not accept segments that are clearly outside the batch or would become zero/negative duration after clamping.
- Batch offset math remains correct for non-zero batch starts.
- Focused tests cover: normal segment mapping, end drift clamp, start drift clamp, material escape rejection, and no regression to local deterministic smoke.
- Do not change OpenAI request payload shape or media batching behavior unless necessary.

# Constraints
- Do not hide large timestamp bugs with unlimited clamping.
- Do not expose OpenAI payloads, owner tokens, upload URLs, or stack traces to HTTP clients.
- Do not run real OpenAI calls in tests.
- Keep the fix source-level and small.

# Pointers
- Failure came from live hosted app after OpenAI key deploy: `Whisper segment timestamp escaped its audio batch range`.
- Code: `grand_wizard_backend/adapters.py`, `OpenAIWhisperTranscriptionService.transcribe`.
- Existing tests: `tests/test_foundation.py`, `tests/test_production_media_pipeline.py`.

## Blast radius (predicted)

- grand_wizard_backend/adapters.py
- tests/test_foundation.py
- tests/test_production_media_pipeline.py
- .omp/line/context/decisions.md
