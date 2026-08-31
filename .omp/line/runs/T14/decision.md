# T14 decision

Recognize only the backend-defined `state: "failed"` as a new terminal browser-console job state inside `advanceJobUntilDelivered`. The loop now checks each current/advanced job payload before issuing the next `/advance`; `delivered` still resolves into the existing result-fetch path, while `failed` throws a `ConsoleError` at `job-process` with a fixed processing-failure label and sanitized `failure_reason`.

## Why
- The backend already serializes failed jobs as HTTP-200 terminal payloads, so the client should consume that contract instead of retrying or waiting for a delivery that cannot occur.
- Throwing the existing `ConsoleError` type keeps auth, HTTP, network, result-fetch, and UI error handling conventions intact.
- Keeping the owner-visible message to `failure_reason` only avoids leaking owner tokens, traces, or unrelated response fields.

## Tradeoffs
- `failure_reason` is sanitized and then rendered through `textContent`; markup remains readable as literal text rather than being interpreted.
- Unknown job states keep the previous advance behavior. The only newly terminal state here is `failed`, per the task card.

## Alternatives rejected
- Adding retries, timers, polling controls, or recovery UI was rejected because failed is already a backend terminal state and recovery is out of scope.
- Fetching `/result` for failed jobs was rejected because the result API is delivered-only under the existing contract.
