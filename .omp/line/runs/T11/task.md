# T11 — Make job and upload session IDs collision-proof

status: rework · rework: 0 · created: 2026-08-31T00:17:08.042Z

## Spec

## Goal
Replace metadata-derived upload and job identities with per-invocation opaque, collision-resistant identifiers. Mint an `upload_session_id` when `/uploads` creates direct-upload instructions and mint a fresh `job_id` when `/jobs` creates a processing run; carry the upload ID into `MediaSource.source_id` and use the job ID as the root for every derived asset, temporary path, and persisted job record. Keep the existing human-readable filename metadata separate from identity: apply the existing safe filename normalization to path/display components, but never derive identity from owner, filename, byte size, or duration. Preserve legacy serialized jobs and their display names without a migration rewrite.

## Acceptance criteria
- **Opaque ID contract:** New upload sessions and jobs receive non-blank UUIDv4/ULID-style IDs generated per invocation (never a slug/hash of owner + filename + size + duration, and never a timestamp-only value). The generator has a narrow injectable seam so uniqueness tests remain deterministic. The upload response exposes the generated session ID, and the job-create flow carries that ID through to the source record (with a fresh job ID for each create); direct/legacy job creation without an upload-session field mints a fresh source ID rather than falling back to filename-derived identity.
- **Upload uniqueness and path shape:** Two authenticated `/uploads` calls with identical owner, filename, byte size, duration, and content type return different session IDs, `upload.storage_path` values, and `source_uri` values. Each path remains `uploads/{safe-owner}/{generated-session-id}/{safe-filename}` (or an equivalent owner-scoped shape), keeps the same sanitized filename leaf, and keeps `source_uri`, `upload.url`, and `upload.storage_path` mutually consistent for both local and Firebase creators.
- **Job and asset uniqueness:** Creating/running jobs from those two session responses yields different `job_id` values and source IDs, leaves both jobs retrievable in the local/Firestore-shaped stores, and does not overwrite either job. A deterministic full pipeline run for both jobs proves every derived asset identity/URI (audio batches, rendered clips, and full-text output at minimum) and any job-scoped temporary/storage path is distinct and rooted in the generated job ID.
- **Display-name compatibility:** Generated IDs never replace the human-facing filename fields. The upload response, `MediaSource.filename`, owner library item, result/source-video metadata, and rendered/display filenames remain readable and retain the current safe-name behavior. A legacy serialized job fixture with the old slug-based `job_id`/`source_id` and an existing filename decodes, persists, and remains readable through the existing read/library/result paths.
- **Authorization and source validation:** Existing owner authentication behavior remains unchanged (unauthenticated `/uploads` and job endpoints still return 401; cross-owner reads/advances/results remain 404 even when a caller supplies a generated ID or spoofs an owner query/body). Production source loading continues to require the configured Firebase bucket, safe non-traversal paths, and the authenticated owner's `uploads/{owner}/` prefix; generated session segments are accepted without weakening any of those checks.
- **Serialization and persistence consistency:** `to_primitive`/decode round trips preserve the exact generated `upload_session_id`/source ID, job ID, and nested asset IDs without regenerating or re-slugging them. Firestore-shaped job persistence uses the generated job ID as the document key, and asset stores use the generated asset IDs in their object paths/URIs; loading either newly created job returns the same IDs and filename metadata that was saved. Focused API, adapter, pipeline, serialization, and browser-flow tests cover the new field/carry-through contract without relying on random collisions.

## Constraints
- Keep the single-owner/private-service authorization model; do not introduce accounts, tenants, user lookup, or a broad auth redesign.
- Do not use filename, owner, byte size, duration, or a deterministic metadata digest as a production identity. UUID/ULID generation must be collision-resistant and use the standard-library/dependency conventions already present unless a compelling repository constraint requires otherwise.
- Keep the owner path segment, safe filename normalization, configured-bucket checks, traversal checks, and source ownership validation intact. A client-supplied session ID is metadata/routing context, not an authorization bypass.
- Preserve existing endpoint behavior and legacy Firestore readability; add only the explicit session-ID carry-through needed by the upload-to-job flow. Do not rewrite old documents or remove old display-name fields.
- Update all affected callers/tests (including the dependency-free browser flow) and keep tests deterministic and focused; no unrelated workflow, account, or media-quality changes.

## Pointers
- `grand_wizard_backend/pipeline.py:86-100,190-200` — job creation saves immediately, while `_new_job` currently derives `source_id`/`job_id` from owner and filename.
- `grand_wizard_backend/adapters.py:60-108,109-141` — local/Firebase job stores key state by `job_id`; local assets key bytes by `MediaAssetId`.
- `grand_wizard_backend/adapters.py:227-310` — local/Firebase upload creators and metadata-derived `raw_video_upload_path`.
- `grand_wizard_backend/adapters.py:353-405` — Firebase source loading, configured-bucket, traversal, and owner-prefix validation.
- `grand_wizard_backend/adapters.py:430-512,570-573,1143-1188,1252-1278` — job-scoped temp paths and deterministic/production asset IDs and URIs.
- `grand_wizard_backend/ports.py:28-50,99-149` — job-create and upload-session request/response contracts.
- `grand_wizard_backend/http_api.py:79-153,155-195,224-317,351-370` — authenticated routes, job/source access checks, and payload parsing.
- `grand_wizard_backend/serialization.py:31-78` — generic serialization and explicit job/source ID decoding.
- `web/app.js:169-189,295-363` and `web/app.test.js:100-200` — browser upload response → direct upload → job payload carry-through.
- `tests/test_http_api.py:343-393,493-506,766-800` — upload contract, auth enforcement, and Firebase upload path tests.
- `tests/test_foundation.py:152-200,633-645` and `tests/test_production_media_pipeline.py:48-68,87-92` — full local workflow, Firestore serialization, and production source ownership/path tests.

_Promoted from idea I3._

## Human answer (2026-08-31T01:22:33.002Z)

Do not block for rework/environment issues. Preserve the dirty default-branch changes, keep fixing, and retry landing until it works.

## Blast radius (predicted)

- grand_wizard_backend/domain.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/pipeline.py
- grand_wizard_backend/adapters.py
- grand_wizard_backend/http_api.py
- grand_wizard_backend/serialization.py
- web/app.js
- web/app.test.js
- tests/test_http_api.py
- tests/test_foundation.py
- tests/test_production_media_pipeline.py
