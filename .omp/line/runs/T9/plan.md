# T9 plan

## Rework #2 approach
- Bind legacy `GET /jobs/{job_id}` and `GET /jobs/{job_id}/delivery` to `runtime_settings.owner_id` at the route boundary, just like the T9 library/result reads.
- Treat any `owner_id` query parameter on those legacy reads as an assertion that must match the authenticated owner id; a spoofed or mismatched query returns `404`.
- Keep missing legacy jobs as `404`, delivered-only enforcement for delivery responses, and successful owner-browser state/delivery reads unchanged.
- Add focused backend tests that build an `other-owner` delivered job and prove the authenticated owner token cannot read its state or delivery with no `owner_id` and cannot read either endpoint with `owner_id=other-owner`.
- Re-run the focused T9 HTTP API tests for legacy create/get/delivery, library cross-owner isolation, reopened result detail, and the new legacy cross-owner assertions only.

## Files expected to touch
- `grand_wizard_backend/http_api.py`
- `tests/test_http_api.py`
- `.omp/line/runs/T9/plan.md`
- `.omp/line/runs/T9/decision.md`
- `.omp/line/runs/T9/handoff.md`

## Focused test plan
- `python -m unittest tests.test_http_api.JobHttpApiTests.test_create_get_and_delivery_routes_share_local_job_state tests.test_http_api.JobHttpApiTests.test_delivered_job_library_is_owner_scoped_delivered_only_and_newest_first tests.test_http_api.JobHttpApiTests.test_reopened_result_returns_delivery_detail_and_source_video_link_when_available tests.test_http_api.JobHttpApiTests.test_reopened_result_keeps_artifacts_when_original_source_link_is_unavailable tests.test_http_api.JobHttpApiTests.test_legacy_job_state_and_delivery_reads_are_bound_to_authenticated_owner`
