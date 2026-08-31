# Decision

T11 replaces metadata-derived upload/job identity with generated opaque IDs using a narrow `OpaqueIdGenerator` callable seam and UUIDv4 default.

## Chosen approach
- Added a tiny shared identifier module so upload creators and the pipeline use the same default UUIDv4 generator while tests can inject deterministic sequences.
- Upload creators mint `upload_session_id` before constructing paths and use `uploads/{safe-owner}/{safe-session}/{safe-filename}` for both local and Firebase instructions.
- Job creation accepts optional `upload_session_id`; when present it becomes `MediaSource.source_id`, while every create always mints a fresh generated `job_id`.
- Direct job creation without an upload session mints a fresh generated source ID and job ID, preventing identical owner/filename/duration inputs from colliding.
- New job/source display filenames are normalized with the existing safe filename logic; persisted legacy decoded filenames are left untouched.
- Derived asset IDs and URIs keep their existing job-rooted shape, so switching `job_id` to a generated value automatically roots audio batches, rendered clips, full-text outputs, Firebase object keys, and temp paths in the opaque job ID.

## Tradeoffs
- The generated ID is accepted as metadata on `/jobs`; authorization still comes from the authenticated owner and source URI validation, preserving the existing private single-owner model.
- Rendered clip download/display filenames now use the safe source filename plus highlight ID instead of the generated job ID, keeping asset identity opaque but human-facing names readable.
- Existing legacy documents are not rewritten or re-normalized; decode preserves their old slug IDs and display filenames exactly.

## Alternatives rejected
- Hashing owner/filename/size/duration was rejected because it preserves the collision/overwrite class this task removes.
- Prefixing UUIDs with `job-`/`source-` was rejected because the UUID string alone is already a safe opaque document/object root and keeps the contract narrow.
- Validating that `upload_session_id` appears in `source_uri` was rejected for now because source authorization is already enforced by bucket/path/owner checks and client-supplied session IDs are routing metadata, not an authorization boundary.
