# T18 handoff

- Production Firebase source reuse is scoped to a `FirebaseStorageMediaSourceLoader` instance, not a durable temp cache.
- The cache key is job id + owner id + source id + bucket/blob; source temp paths also include owner id.
- The `.source.json` sidecar records identity, Firebase generation or fallback freshness, local size, and local SHA-256.
- With Firebase generation present, generation is the only freshness key; fallback freshness intentionally ignores mutable `etag`, `updated`, and custom metadata.
- Missing, empty, sidecar-mismatched, generation/fallback-freshness-changed, or checksum-mismatched local source files force a fresh Storage download, even if size and mtime still match.
- `FfmpegMediaProcessor` still calls `load_source` at extraction/render boundaries; timestamp/range behavior is unchanged.
- Do not extend this into browser multi-request execution without the backend worker lease/scheduler task.
