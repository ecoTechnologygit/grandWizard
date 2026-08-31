# Handoff

- `web/app.js` already treats `job-process` as a first-class `STEP_ORDER` stage.
- `runWorkflow` emits `job-process` active during every advance call and done only after delivery.
- `showError` maps `ConsoleError.stage` through `markErrorStep`, so processing failures surface on the timeline row.
- `web/app.test.js` now checks static `#run-steps` order/labels and processing success/failure state sequencing.
- Keep future web-console tests dependency-free unless the console intentionally adopts a DOM test runtime.
