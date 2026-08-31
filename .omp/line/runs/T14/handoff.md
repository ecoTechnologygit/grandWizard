# T14 handoff

- Browser workflow now treats job payload `state: "failed"` as terminal at `job-process`.
- Failed jobs throw `ConsoleError("job-process", "Processing failed: ...")` and never call `/result`.
- `failure_reason` is the only backend field surfaced for failed jobs; it is sanitized and rendered through `textContent`.
- Blank/missing failure reasons use `Processing failed: The job failed before delivery.`
- `web/index.html` now includes a `data-step="job-process"` timeline item between job creation and delivery fetch.
- Delivered jobs still advance until `delivered`, fetch `/result` once, and mark processing/delivery done.
