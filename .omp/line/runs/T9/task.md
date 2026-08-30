# T9 — Add saved results library

status: rework · rework: 4 · created: 2026-08-30T22:22:26.836Z

## Spec

## Goal
Let a creator return to previous completed clipping jobs and reopen the full result set for each delivered job: original long-form upload access, rendered clips, transcript, summary, platform captions/copy, and delivery links. This sharpened scope excludes manual clip trimming/editing for now; that should become a separate idea/task after the library is clear.

## Acceptance criteria
- The web console exposes a previous-results/library view for the authenticated owner.
- The library lists delivered jobs only; created, in-progress, failed, or otherwise incomplete jobs are not shown.
- Delivered jobs are listed newest first.
- Each listed job includes enough identifying information for a creator to recognize it later, at minimum original filename and completion time if available.
- Selecting a previous delivered job shows the same result detail currently available after a job completes: clip downloads, clip metadata/source ranges, transcript, summary, and platform caption/copy.
- The reopened result includes a secure download/open link for the original long-form uploaded video when that source is still available from storage.
- Users cannot see jobs owned by another owner token/owner id.
- Manual start/end trim handle editing is explicitly out of scope for this task.
- Search, filters, pagination, retrying failed jobs, deletion, renaming, and clip trimming are out of scope for this first task.

## Constraints
- Do not build a general video editor in this task.
- Preserve private/invite-only owner access semantics already used by the console/API.
- Prefer reusing persisted `clip_jobs` state and delivery serialization instead of duplicating result data into a second store unless the current persistence model cannot support owner-scoped listing.
- If the original upload no longer exists or cannot produce a download/open link, the UI should show that source-video access is unavailable without hiding the clips/transcript/captions.

## Pointers
- Backend owner-scoped delivered-job listing and original-source link generation likely touch `grand_wizard_backend/adapters.py`, `grand_wizard_backend/ports.py`, `grand_wizard_backend/http_api.py`, and `grand_wizard_backend/serialization.py`.
- Frontend library/result navigation likely touches `web/app.js`, `web/index.html`, `web/styles.css`, and `web/app.test.js`.
- Behavioral coverage likely belongs in `tests/test_http_api.py` and `web/app.test.js`.

_Promoted from idea I1._

## Human answer (2026-08-30T23:33:04.929Z)

Approved one extra targeted rework cycle. Bind `_advance_job` to `runtime_settings.owner_id`, reject spoofed `owner_id`, return 404 for other-owner jobs, and add the focused backend test.

## Human answer (2026-08-30T23:40:49.844Z)

Approved: keep going until fixed. Proceed with targeted rework cycles as needed to satisfy T9 acceptance criteria and reviewer findings, starting with preserving query strings in `main.py:api` and adding focused fake-request coverage.

## Blast radius (predicted)

- grand_wizard_backend/adapters.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/http_api.py
- grand_wizard_backend/serialization.py
- tests/test_http_api.py
- web/app.js
- web/index.html
- web/styles.css
- web/app.test.js
