# T18 — Reuse one materialized source per server-side job run

status: queued · rework: 0 · created: 2026-08-31T00:17:27.966Z

## Spec

## Goal
After backend-owned job execution exists, ensure a production media job materializes each Firebase Storage source video once per server-side job run/lease and reuses that verified local source for extraction and clip rendering instead of downloading the same long-form video again across stages.

## Acceptance criteria
- The task is explicitly sequenced after the server-side job execution work from I2/P1; it does not try to solve browser-driven multi-request execution by itself.
- During one backend-owned job run/lease, the Firebase source video is downloaded/materialized at most once for a given job/source generation and then reused by audio extraction and clip rendering.
- Reuse is guarded by source identity metadata: job id, owner id, bucket/blob path, and Firebase generation when available; if generation is unavailable in a test double, checksum/size metadata or an equivalent stable freshness signal may stand in.
- If the local materialized source is missing, empty, stale, or fails validation, the pipeline re-materializes it safely instead of using bad bytes.
- Deterministic tests prove extraction plus rendering for the same production job/source does not trigger duplicate Storage downloads in the normal path.
- Deterministic tests prove stale/missing materialized source data is rejected or refreshed before use.
- The change must not alter clip timestamp ranges, transcript ranges, owner-source validation, or existing source download authorization rules.

## Constraints
- Do not introduce a separate product workflow or UI surface; this is a backend performance/reliability improvement.
- Do not rely on Cloud Functions temp directories being durable across unrelated invocations.
- Prefer one verified materialization within a backend worker lease over a global cache with unclear lifetime or cleanup semantics.
- Keep source reuse scoped to the same owner/job/source identity; never share source files across owners.
- This task should not duplicate the server-side worker scheduler from I2/P1; it depends on that work or lands after it.

## Pointers
- Evidence currently points at `grand_wizard_backend/pipeline.py:249-289` where production pipeline instances are constructed per request/run.
- Source materialization likely touches `grand_wizard_backend/adapters.py` around `FirebaseStorageMediaSourceLoader.load_source` and `FfmpegMediaProcessor.extract_audio`/`render_clip`.
- Contracts may need small extensions in `grand_wizard_backend/ports.py` if source identity/freshness metadata must be exposed explicitly.
- Focused tests likely belong in `tests/test_production_media_pipeline.py` with fake Storage blob download counters and stale/missing local source cases.

_Promoted from idea I10._

## Blast radius (predicted)

- grand_wizard_backend/adapters.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/pipeline.py
- tests/test_production_media_pipeline.py
