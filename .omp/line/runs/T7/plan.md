# T7 plan

## Approach
- Keep local/default runtime on deterministic adapters.
- Add explicit production-only OpenAI/ffmpeg/Firebase Storage adapters and fail closed when required production config is absent.
- Extend settings with a non-secret OpenAI text/highlight model and temp directory.
- Implement source loading for owner-scoped `gs://<configured bucket>/uploads/<owner>/...` videos.
- Implement ffmpeg media processing with temp files, timestamped audio batches, clip cutting, and narration muxing.
- Implement OpenAI structured highlight/text generation via injected client boundaries, validating model JSON before mutating job state.
- Wire production runtime to Firebase source loader, ffmpeg processor, OpenAI transcription/text/narration, and Firebase asset storage.
- Preserve platform registry extensibility by deriving prompts/contracts from `PlatformTextConfig` entries.

## Files likely touched
- `grand_wizard_backend/settings.py`
- `grand_wizard_backend/ports.py`
- `grand_wizard_backend/adapters.py`
- `grand_wizard_backend/pipeline.py`
- `grand_wizard_backend/serialization.py` if new fields require serialization changes
- `.env.example`
- `requirements.txt`
- `tests/test_foundation.py` / focused new test module
- `.omp/line/context/repo-map.md`
- `.omp/line/context/decisions.md`

## Test plan
- Focused deterministic unit tests only, with fake OpenAI/storage/ffmpeg runners.
- Cover production component selection and missing OpenAI key safe failure.
- Cover Storage source URI validation/rejection for unsupported, wrong bucket, and non-owner paths.
- Cover ffmpeg audio batch offset math and clip metadata matching highlight ranges.
- Cover OpenAI transcription payload and segment timestamp shifting.
- Cover OpenAI Responses JSON validation for ranges, platform ids/captions, and segment references.
- Cover no OpenAI key/token leakage in safe failure payloads.
