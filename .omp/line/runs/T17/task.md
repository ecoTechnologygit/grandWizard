# T17 — Show the processing stage in the console timeline

status: queued · rework: 0 · created: 2026-08-31T00:17:25.789Z

## Spec

## Goal
Make the long-running `job-process` phase visible in the web console status timeline. After `job-create` completes, operators should see clip processing move through the same active, completed, and failed states as the surrounding workflow stages before results are fetched.

## Acceptance criteria
- `#run-steps` in `web/index.html` contains exactly one visible `<li data-step="job-process">` with a clear processing label (for example, `Process clip`), ordered between `job-create` and `delivery-fetch`; the existing rows, labels, and order are otherwise unchanged.
- A successful workflow test in `web/app.test.js` captures the existing progress callback and proves that processing emits `is-active`-equivalent progress before it emits done after the job reaches `delivered`; `delivery-fetch` does not become active until processing is done. Repeated active notifications while multiple advance calls are made are allowed, but processing must not be reported done early.
- A processing failure test exercises a non-success response from the job advance/process request and proves the failure is attributed to `job-process`, the processing row receives the existing `is-error` state through the console error path, and the visible error card uses the existing human-readable/sanitized processing message. The processing row must not also be reported done, and delivery fetch must not be started.
- Focused `web/app.test.js` coverage verifies the timeline item’s `data-step`/order plus the successful active→done and failed→error paths, while retaining assertions that upload session, direct upload, job creation, and delivery fetch still transition and the successful workflow still returns results.
- Run the focused web test (`make web-test`, equivalent to `node web/app.test.js`) and keep it passing; no backend or browser-wide regression is introduced.

## Constraints
- Keep the existing step identifiers, `STEP_ORDER`, progress callback contract, advance/polling behavior, and error-sanitization/human-stage paths. Fix the missing observable row/wiring rather than inventing a second progress protocol.
- Limit the change to the small web-console timeline behavior and its focused tests. Reuse the generic `is-active`, `is-done`, and `is-error` timeline classes; do not redesign the progress UI, add new layout/styling, alter backend/API behavior, or change client workflow semantics.
- Do not expose raw backend payloads or credentials in the processing failure message. Preserve the existing stage attribution for unrelated auth, upload, create, and delivery failures.

## Pointers
- `web/index.html:107-113` — current status timeline markup; the processing row is missing between job creation and delivery fetch.
- `web/app.js:12` — `STEP_ORDER` already includes `job-process`.
- `web/app.js:280-363` — processing advance loop and progress sequence (`active`, then `done`, then delivery fetch).
- `web/app.js:560-578` and `web/app.js:813-818` — generic timeline state/error marking and console error path.
- `web/app.test.js:95-209` and `web/app.test.js:313-380` — workflow and stage-error fixtures to extend with focused timeline assertions.
- `web/styles.css:381-434` — existing generic timeline classes; no visual redesign is needed.
- `Makefile:12-13` — focused web test command.

_Promoted from idea I9._

## Blast radius (predicted)

- web/index.html
- web/app.js
- web/app.test.js
