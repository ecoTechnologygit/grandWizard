# T19 — Segment the website client into focused operator pages

status: queued · rework: 0 · created: 2026-08-31T03:25:00.934Z

## Spec

## Goal
Redesign the existing website client into a minimal, premium, page-segmented private operator workspace without changing backend workflow semantics. Split the current single long console into focused page-like views for active work, previous clipping results, and settings/access setup. Make delivered output safer and faster to use by placing each clip/download action next to its matching caption/description text in the same card or row.

This is the first linked task. It prepares the UX surface for later owner-defined platform templates and platform-ready render variants, but it does not implement template authoring or new media variant generation.

## Acceptance criteria
- The website client has three distinct top-level views or page-like sections:
  - **Current job** — video selection, platform selection using the current registry/checkbox behavior, upload/run action, active job id, progress timeline, errors, and current delivery output.
  - **Previous clips** — owner-scoped delivered job library and previous result review, separate from the active upload/run flow.
  - **Settings** — backend URL, owner token/access pass import, owner id, and local credential/config management.
- Navigation between views is obvious, keyboard-accessible, and compatible with Firebase static hosting. Reloading or deep-linking should land on a valid view without server rewrites beyond the existing hosting fallback.
- The visual design is simplified and premium: fewer competing panels per screen, restrained color, strong spacing/typography, clear primary action, polished empty/loading/error states, and no generic admin-dashboard clutter.
- Existing current-job workflow semantics remain intact: access pass handling, upload session creation, direct upload, job creation, advance until delivered/failed, delivery fetch, status timeline, safe error rendering, and owner scoping still behave as before.
- Previous clipping work remains owner-scoped and cannot expose jobs/results without the existing owner token/id requirements.
- Settings/access setup is removed from the active job surface except for concise missing-setup prompts that link to Settings.
- Delivered result cards pair each downloadable clip/source/platform-ready asset currently available with its matching caption/description/platform text in the same visible unit. The owner should not need to scroll to a separate text area to know which caption belongs to which download.
- Inline transcript/summary and full-text metadata download behavior from the current result contract remains available without confusing it with per-clip caption copy.
- Focused `web/app.test.js` coverage verifies view navigation, settings persistence/access prompts, active workflow still completes and fails safely, previous-results separation, and clip/download-to-text pairing.
- Run `make web-test` or `node web/app.test.js` for the focused website contract.

## Constraints
- Website/client-only scope unless a tiny test fixture adjustment is unavoidable; do not change backend API semantics, job processing, platform templates, media rendering, or social posting.
- Do not add public accounts, teams, billing, push notifications, or external platform publishing.
- Do not weaken owner authentication, token safety, owner-id scoping, URL safety, or existing error sanitization.
- Keep the app dependency-light/static-hosting friendly; avoid introducing a heavy frontend framework unless the existing repo convention already supports it.
- Preserve all existing user-facing capabilities while relocating them into clearer views.

## Pointers
- `web/index.html` — current single-page console structure to segment.
- `web/app.js` — access-pass storage, workflow orchestration, result rendering, library behavior, and safe errors.
- `web/styles.css` — visual system to simplify and elevate.
- `web/app.test.js` — dependency-free browser contract tests to update.
- `.omp/line/context/vision.md:48-56` — private cloud-first access and post-ready output quality.
- `grand_wizard_backend/http_api.py` and `tests/test_http_api.py` — existing owner-scoped result/library contracts that should remain unchanged.

_Promoted from idea I11._

## Blast radius (predicted)

- web/index.html
- web/app.js
- web/styles.css
- web/app.test.js
