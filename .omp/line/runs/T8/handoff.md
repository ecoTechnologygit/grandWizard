# T8 Handoff

- Whisper segment boundary normalization lives in `grand_wizard_backend/adapters.py` before `OpenAIWhisperTranscriptionService`.
- The only tolerated escape is <=250 ms at the batch start or end; larger escapes still raise `ValueError`.
- Persisted `TranscriptSegment.source_range` values remain strictly contained in the originating `AudioBatch.source_range`.
- Non-zero batch offset math is covered by `OpenAITranscriptionBoundaryTests.test_whisper_payload_and_batch_offset_math_are_deterministic`.
- Drift and rejection behavior use fake OpenAI clients in `tests/test_production_media_pipeline.py`; no real OpenAI call is needed.
