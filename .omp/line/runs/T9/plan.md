# T9 plan

## Rework #4 approach
- Preserve the Firebase request query string at `main.py:api` by passing the shared router a full path built from the framework path plus `query_string`.
- Keep all authorization and owner-scope behavior in `grand_wizard_backend.http_api`; only fix the cloud entrypoint so production requests reach `_query_params`.
- Add fake Firebase request coverage that exercises `main.api(...)` end to end for `GET /jobs?owner_id=owner-browser`, `GET /jobs/{job_id}/result?owner_id=owner-browser`, and spoofed `owner_id=other-owner` rejection on legacy state, legacy delivery, and advance.
- Re-run existing focused T9 HTTP API coverage plus the cloud entrypoint test that proves query preservation.

## Files expected to touch
- `main.py`
- `tests/test_foundation.py`
- `.omp/line/runs/T9/plan.md`
- `.omp/line/runs/T9/decision.md`
- `.omp/line/runs/T9/handoff.md`

## Focused test plan
- `python -m unittest tests.test_foundation.FirebaseEntrypointTests.test_firebase_function_entrypoint_preserves_query_strings_for_owner_scoped_routes`
- `python -m unittest tests.test_foundation.FirebaseEntrypointTests.test_firebase_function_entrypoint_loads_and_uses_shared_router_auth`
- `python -m unittest tests.test_http_api.JobHttpApiTests.test_create_get_and_delivery_routes_share_local_job_state tests.test_http_api.JobHttpApiTests.test_delivered_job_library_is_owner_scoped_delivered_only_and_newest_first tests.test_http_api.JobHttpApiTests.test_reopened_result_returns_delivery_detail_and_source_video_link_when_available tests.test_http_api.JobHttpApiTests.test_reopened_result_keeps_artifacts_when_original_source_link_is_unavailable tests.test_http_api.JobHttpApiTests.test_legacy_job_state_and_delivery_reads_are_bound_to_authenticated_owner tests.test_http_api.JobHttpApiTests.test_advance_route_is_bound_to_authenticated_owner tests.test_http_api.JobHttpApiTests.test_firebase_style_api_prefix_uses_same_create_get_delivery_routes`

## Focused verification
- Passed: `python -m unittest tests.test_foundation.FirebaseEntrypointTests.test_firebase_function_entrypoint_preserves_query_strings_for_owner_scoped_routes`
- Passed: `python -m unittest tests.test_foundation.FirebaseEntrypointTests.test_firebase_function_entrypoint_loads_and_uses_shared_router_auth`
- Passed: `python -m unittest tests.test_http_api.JobHttpApiTests.test_create_get_and_delivery_routes_share_local_job_state tests.test_http_api.JobHttpApiTests.test_delivered_job_library_is_owner_scoped_delivered_only_and_newest_first tests.test_http_api.JobHttpApiTests.test_reopened_result_returns_delivery_detail_and_source_video_link_when_available tests.test_http_api.JobHttpApiTests.test_reopened_result_keeps_artifacts_when_original_source_link_is_unavailable tests.test_http_api.JobHttpApiTests.test_legacy_job_state_and_delivery_reads_are_bound_to_authenticated_owner tests.test_http_api.JobHttpApiTests.test_advance_route_is_bound_to_authenticated_owner tests.test_http_api.JobHttpApiTests.test_firebase_style_api_prefix_uses_same_create_get_delivery_routes`
- Passed after final entrypoint helper spacing cleanup: `python -m unittest tests.test_foundation.FirebaseEntrypointTests.test_firebase_function_entrypoint_loads_and_uses_shared_router_auth tests.test_foundation.FirebaseEntrypointTests.test_firebase_function_entrypoint_preserves_query_strings_for_owner_scoped_routes`
