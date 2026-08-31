# T19 handoff

- Web navigation is hash-based: `#current-job`, `#previous-clips`, `#settings`; invalid hashes fall back to Current job.
- Settings keep the existing `grandWizard.backendUrl`, `grandWizard.ownerToken`, and `grandWizard.ownerId` localStorage keys.
- Current job results render into `#results`; previous-library selections render into `#previous-results` to avoid overwriting active work.
- `runWorkflow` accepts optional `onJobCreated(job)` for UI job-id display; backend request order/payloads are unchanged.
- Delivery clip cards pair downloads with highlight reason and platform captions by `highlight_id`, then source range, then index fallback.
- Full transcript/summary plus transcript metadata download remain whole-job UI, not per-clip copy.
