# Decision

Extended the focused web console contract tests rather than changing the app workflow implementation, because `STEP_ORDER`, the `job-process` progress calls, the console error path, and the timeline markup already use the intended generic step/state model in this worktree.

## Why this approach
- The missing risk was observable coverage: the successful workflow only asserted processing/delivery completion, and the UI failure test covered a terminal `failed` job payload instead of a non-success processing/advance response.
- The new timeline markup parser verifies the static `#run-steps` item order, labels, and that there is exactly one visible `job-process` row without adding browser dependencies.
- The successful workflow test now records progress and fetch sequencing together, proving processing becomes active, is not done until the delivered advance response is observed, and delivery fetch is not activated until processing is done.
- The UI processing failure test now drives a non-success advance response through `init`/`showError`, proving `job-process` receives `is-error`, never receives `is-done`, and delivery fetch is not started.

## Alternatives rejected
- Changing `app.js` progress semantics was rejected because the existing implementation already emits `job-process` active before each advance and done after delivery.
- Adding CSS or markup redesign was rejected as outside the task constraints and unnecessary for the generic `is-active`/`is-done`/`is-error` timeline classes.
- Adding a DOM dependency for HTML assertions was rejected because the existing dependency-free Node smoke test can verify the simple static timeline contract directly.
