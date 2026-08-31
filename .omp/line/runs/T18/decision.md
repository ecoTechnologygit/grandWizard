# T18 decision

Implemented source reuse at the Firebase Storage source-loader boundary instead of adding a scheduler, browser workflow, global cache, or media-processor-specific shortcut.

The loader is already the one production component shared by ffmpeg audio extraction and clip rendering inside a constructed backend pipeline. Keeping the optimization there makes reuse naturally scoped to one backend-owned run/lease: a pipeline/runtime instance has one loader instance, and the in-memory entry is keyed by job id, owner id, source id, bucket, and blob path. New pipeline instances do not trust leftover temp files as a durable cache.

Each materialization now writes and validates a sidecar containing source identity metadata plus local size and SHA-256. Firebase generation is captured as the authoritative freshness key when the blob exposes it, so metadata-only changes such as `etag`, `updated`, or custom metadata do not force a duplicate download for the same job/source generation. When generation is unavailable, the fallback identity uses only intrinsic size/checksum-style fields (`size`, `crc32c`, `md5_hash`). Reuse is rejected if the cached source identity changes, if the local file or sidecar is missing, if the local file is empty, or if the local bytes do not match the recorded checksum even when size and mtime still match.

Rejected alternatives:
- A global temp cache shared across invocations: unclear lifetime/cleanup and risks cross-owner reuse.
- Passing raw paths through every pipeline stage: wider contract churn while the existing loader seam already governs source authorization and materialization.
- Browser/request-level coordination: out of scope and explicitly sequenced after backend-owned job execution work.
