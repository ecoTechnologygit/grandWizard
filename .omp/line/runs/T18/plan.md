# T18 plan

## Approach
- Treat this as a backend-only optimization sequenced after server-side job execution: keep reuse scoped to one constructed production pipeline/job run and do not add scheduler, UI, durable global cache, or source auth changes.
- Research existing production runtime wiring, Firebase source loader, ffmpeg processor interfaces, and production-media test fakes before editing.
- Add a small source materialization/reuse contract that carries owner/job/source identity plus generation-or-freshness metadata and validates the local source before reuse.
- Ensure production pipeline execution materializes once for a job/source identity and passes the verified local source to both audio extraction and clip rendering.
- Cover the normal extraction+rendering path with fake Storage download counters, plus stale/missing/empty materialized source refresh cases.

## Files expected to touch
- grand_wizard_backend/ports.py
- grand_wizard_backend/adapters.py
- grand_wizard_backend/pipeline.py
- tests/test_production_media_pipeline.py
- .omp/line/runs/T18/{plan.md,decision.md,handoff.md}

## Focused test plan
- Run only the production media pipeline tests that cover Firebase source loading/materialization and the new reuse/refetch behavior.
