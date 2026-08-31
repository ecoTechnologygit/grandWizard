# Plan

## Approach
- Add a small native Swift iOS app under `clients/ios` using Swift Package Manager so the core workflow can be built/tested without project-wide tooling, with an iOS app target ready for Xcode/TestFlight signing.
- Mirror the existing web/backend contract exactly: access-pass parsing, backend bearer requests, direct storage upload with returned method/headers, job create/advance loop, and result fetch.
- Keep implementation separated into testable pieces: pass parsing/keychain storage, video metadata selection/import helpers, API/transport abstractions, workflow coordinator, and SwiftUI view models/views.
- Add deterministic Swift tests using mocked backend/storage transport and fixture files to assert request payloads/order, safe errors, delivery rendering data, credential restoration/clearing, and metadata validation.
- Add focused backend contract coverage only where needed for iOS route fixture parity, without changing backend semantics.

## Files expected to touch
- `clients/ios/**` for app, package, tests, and smoke documentation.
- `tests/test_http_api.py` only if fixture coverage needs a small focused backend contract assertion.
- `.omp/line/runs/T16/{plan.md,decision.md,handoff.md,task.md}` for run artifacts.

## Focused test plan
- Run Swift package tests for the iOS client core (`swift test` in `clients/ios`) if available in the environment.
- Run a focused pytest selection for upload session/job/result route contract fixtures in `tests/test_http_api.py`.
- If Xcode/simulator execution is unavailable, document a simulator/manual smoke procedure in the run artifact while still proving core behavior through Swift tests and backend contract tests.
