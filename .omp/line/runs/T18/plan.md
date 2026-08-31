# T18 plan

## Rework approach
- Fix `_source_identity` so Firebase `generation` is authoritative: when present, do not include mutable freshness fields in the identity. When generation is absent, keep only size/checksum-style fallback fields.
- Fix `_materialization_is_valid` so sidecar metadata and recorded SHA-256 always guard reuse; a matching mtime is not enough to skip byte validation.
- Add deterministic production-media tests for generation-authoritative reuse across metadata-only changes and same-size stale local bytes with restored mtime.

## Files expected to touch
- grand_wizard_backend/adapters.py
- tests/test_production_media_pipeline.py
- .omp/line/runs/T18/{plan.md,decision.md,handoff.md}

## Focused test plan
- Run only `tests/test_production_media_pipeline.py` tests covering Firebase source materialization/reuse/refresh.
