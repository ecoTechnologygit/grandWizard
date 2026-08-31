# Plan


## Rework plan
- Compare `line/T12` with current `main` and the landing conflict around `grand_wizard_backend/pipeline.py`.
- Preserve T12 checkpoint/idempotency semantics while incorporating the landed main-side pipeline changes that conflicted.
- Run only focused deterministic tests covering pipeline checkpoint/retry/reload behavior affected by the rebase.
- Update `decision.md`/`handoff.md` only if conflict resolution changes the prior T12 guidance.
## Approach
- Inspect the existing domain, pipeline, ports, adapters, serialization, and targeted tests for current workflow state transitions and persisted output shapes.
- Make each expensive `ClipPipeline.advance` boundary write its typed result and durable asset references to the `ClipJob` before invoking the next processor/service.
- Ensure resume paths read persisted checkpoint fields and skip completed processors, including persisted rendered clips and generated text.
- Preserve the existing narration checkpoint as the boundary after original clip rendering without adding scheduler/queue/lease behavior.
- Extend deterministic fakes/tests to record boundary ordering, retry/idempotency behavior, serialization reloads, and failure recovery through the existing store/asset seams.

## Likely files to touch
- `grand_wizard_backend/pipeline.py`
- `grand_wizard_backend/domain.py`
- `grand_wizard_backend/ports.py` only if a minimal typed-field/seam adjustment is required
- `grand_wizard_backend/adapters.py` only if durable audio/clip loading or fake behavior needs adjustment
- `grand_wizard_backend/serialization.py`
- `tests/test_foundation.py`
- `tests/test_http_api.py` or `tests/test_production_media_pipeline.py` only if existing contracts need focused updates

## Focused test plan
- Run focused `unittest` nodes in `tests/test_foundation.py` covering full workflow, resume from `CLIPS_RENDERED`, state store persistence, ordered checkpoints, and retry failures.
- Run focused `unittest` nodes in `tests/test_http_api.py`/`tests/test_production_media_pipeline.py` covering the T11 ID seam and durable media adapter behavior touched by the rebase.
- Avoid project-wide suites and broad formatters; gates will cover full validation after commit.
