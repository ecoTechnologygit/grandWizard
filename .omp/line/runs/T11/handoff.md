# Handoff

- New upload responses include `upload_session_id`; browser job creation forwards it as `upload_session_id`.
- `ClipPipeline._new_job` uses `upload_session_id` as `MediaSource.source_id` when present; otherwise it generates a fresh source ID.
- Every new `job_id` is generated via the injectable `id_generator`; do not reintroduce filename/owner-derived job IDs.
- Upload object paths are `uploads/{safe-owner}/{generated-session-id}/{safe-filename}` for local and Firebase.
- New job/source display filenames are safe-normalized; legacy decoded jobs keep their serialized filenames exactly.
- Asset IDs/URIs/temp paths remain job-rooted, so generated job IDs now separate all derived outputs.
- Production source validation still requires gs://, configured bucket, safe path, and authenticated owner prefix.
