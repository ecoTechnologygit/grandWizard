# T18 handoff

- Production Firebase source reuse is scoped to a `FirebaseStorageMediaSourceLoader` instance, not a durable temp cache.
- The cache key is job id + owner id + source id + bucket/blob; source temp paths also include owner id.
- The `.source.json` sidecar records identity, Firebase generation/freshness, local size, and local SHA-256.
- Missing, empty, sidecar-mismatched, generation/freshness-changed, or modified local source files force a fresh Storage download.
- `FfmpegMediaProcessor` still calls `load_source` at extraction/render boundaries; timestamp/range behavior is unchanged.
- Do not extend this into browser multi-request execution without the backend worker lease/scheduler task.
