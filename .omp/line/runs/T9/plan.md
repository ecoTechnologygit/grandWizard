# T9 plan

## Rework #3 approach
- Bind `POST /jobs/{job_id}/advance` to the authenticated `runtime_settings.owner_id` before returning or mutating job state.
- Treat any `owner_id` query parameter or advance request payload field as an assertion that must match the authenticated owner id; spoofed assertions return `404`, matching the legacy read helper behavior.
- Ensure persisted jobs whose `job.owner_id` differs from the authenticated owner id return `404` before `ClipPipeline.advance()` can expose delivered payloads or mutate rival state.
- Add focused backend coverage proving another-owner delivered jobs cannot be advanced/read through the advance route, with or without a spoofed `owner_id`, and that no rival job data appears in the response.
- Re-run the focused T9 HTTP API tests for create/get/delivery, library isolation, reopened result detail, legacy read isolation, and the new advance-route isolation.

## Files expected to touch
- `grand_wizard_backend/http_api.py`
- `tests/test_http_api.py`
- `.omp/line/runs/T9/plan.md`
- `.omp/line/runs/T9/decision.md`
- `.omp/line/runs/T9/handoff.md`

## Focused test plan
- `python -m unittest tests.test_http_api.JobHttpApiTests.test_create_get_and_delivery_routes_share_local_job_state tests.test_http_api.JobHttpApiTests.test_delivered_job_library_is_owner_scoped_delivered_only_and_newest_first tests.test_http_api.JobHttpApiTests.test_reopened_result_returns_delivery_detail_and_source_video_link_when_available tests.test_http_api.JobHttpApiTests.test_reopened_result_keeps_artifacts_when_original_source_link_is_unavailable tests.test_http_api.JobHttpApiTests.test_legacy_job_state_and_delivery_reads_are_bound_to_authenticated_owner tests.test_http_api.JobHttpApiTests.test_advance_route_is_bound_to_authenticated_owner`

## Focused verification
- Passed: `python -m unittest tests.test_http_api.JobHttpApiTests.test_create_get_and_delivery_routes_share_local_job_state tests.test_http_api.JobHttpApiTests.test_delivered_job_library_is_owner_scoped_delivered_only_and_newest_first tests.test_http_api.JobHttpApiTests.test_reopened_result_returns_delivery_detail_and_source_video_link_when_available tests.test_http_api.JobHttpApiTests.test_reopened_result_keeps_artifacts_when_original_source_link_is_unavailable tests.test_http_api.JobHttpApiTests.test_legacy_job_state_and_delivery_reads_are_bound_to_authenticated_owner tests.test_http_api.JobHttpApiTests.test_advance_route_is_bound_to_authenticated_owner`
