# Plan

- Inspect shared HTTP routing, typed request/response contracts, Firebase/local adapter boundaries, and focused HTTP tests from T3.
- Add upload-session contracts and an upload-session port/adapter pair that returns deterministic local instructions locally and Firebase Storage resumable/direct instructions in production without accepting video bytes.
- Add owner-authenticated `POST /uploads` handling in the shared router with safe JSON/request/configuration errors and keep `/health` unauthenticated plus existing job routes unchanged.
- Ensure returned `source_uri` is deterministic, owner-scoped under `uploads/{owner_id}/...`, sanitized against filename traversal, and acceptable to the existing `POST /jobs` contract.
- Add focused deterministic tests for local sessions, invalid uploads, auth enforcement, production fake adapter behavior/config failures, and no regressions for create/get/delivery routes.
- Update `.env.example`, `.omp/line/context/repo-map.md`, and command/API notes touched by upload sessions.
