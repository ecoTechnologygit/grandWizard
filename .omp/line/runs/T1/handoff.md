# Handoff

- Root commands are `make dev`, `make test`, and `make smoke`; they use `python3` and no external credentials.
- `ClipJobState` in `grand_wizard_backend/domain.py` is the source of truth for workflow order.
- `ClipPipeline.run` persists after every stage and fails jobs explicitly before re-raising errors.
- Local deterministic adapters are only constructed by `build_local_pipeline`; production clients should be injected through `PipelineComponents`.
- Firebase boundaries live in `adapters.py` as Firestore/Storage-shaped adapters and are covered with recording clients.
- OpenAI Whisper/TTS boundaries also live in `adapters.py`; they require injected clients and are not used as local fallbacks.
- Add platforms by appending `PlatformTextConfig` entries to the registry, not by branching in the pipeline.
- `clients/ios/` is only a reserved integration root; no iPhone client behavior exists yet.
