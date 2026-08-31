# T20 — Add backend-persisted caption style templates

status: queued · rework: 0 · created: 2026-08-31T03:25:04.679Z

## Spec

## Goal
Add backend-persisted, owner-private caption style templates that let the owner specify how captions should be written for each clipping job. The website Settings/template area lets the owner create, edit, delete, and select templates. A job references selected backend template IDs; the backend resolves those templates under owner auth; text generation uses the selected template’s caption style prompt; and delivered results show each generated caption beside the matching clip/download area created by I11.

This task is caption-only. Video formatting/render variants, descriptions, first comments, hashtags, social posting, and platform account integrations are explicitly deferred to later iterations.

Backend persistence is chosen. Templates must work across the website client, iPhone client, and future home-network clients rather than living only in browser localStorage.

## Acceptance criteria
- Owner-authenticated backend routes or an equivalent owner-gated API let the owner create, list, update, and delete caption style templates.
- Templates are persisted in the backend store, survive process/browser changes, and are available to all owner clients through the backend contract.
- A caption template record contains at least: generated stable `template_id`, `owner_id`, display name, platform/use-case label, caption style prompt, safe output/display label, created/updated timestamp if the store convention supports it, and bounded prompt text.
- Template validation rejects blank names, blank caption prompts, excessive prompt/name length, malformed payloads, unsafe client-supplied IDs, duplicate owner/template conflicts, unsupported text fields such as description/comment in this task, and wrong-shaped JSON with safe owner-visible errors.
- Template reads/writes preserve owner privacy: unauthenticated and wrong-owner callers cannot list, read, modify, delete, select, or infer another owner’s templates.
- The website Settings/template area can create, edit, delete, and select persisted backend caption templates without storing prompts only in browser localStorage.
- Job creation or advancement references selected caption template IDs. The backend resolves selected templates under owner auth before text generation rather than trusting arbitrary client-supplied prompt bodies in the job payload.
- A job can select one or more caption templates; text generation produces one caption output per selected template per highlight, associated with that template id/name/label.
- Jobs with no selected owner templates continue to use the existing built-in/default platform caption behavior, preserving simple and legacy workflows.
- Delivered results expose each selected template’s generated caption as a matched unit beside the corresponding clip/download area, reducing scroll distance and wrong-copy risk.
- Delivery/result serialization and persisted job decoding are backward-compatible for jobs created before caption templates existed.
- Existing source clips, rendered clips, source ranges, clip timing verification, owner-scoped delivery, and download URLs remain unchanged.
- Focused backend tests cover caption-template CRUD, persistence, validation failures, owner isolation, selected-template job payload/API contract, backend template resolution, template-driven caption prompt selection, delivery serialization, and backward compatibility for jobs without templates.
- Focused website tests cover Settings template CRUD UX, selected-template job submission, safe validation/auth errors, default no-template workflow, and result pairing of generated caption with the matching clip/download area.

## Constraints
- Caption-only scope: do not add video render variants, aspect-ratio transforms, crop/layout modes, codec/container choices, descriptions, first comments, hashtags, or social posting in this task.
- Do not add public platform OAuth, public accounts, teams, billing, or multi-user SaaS behavior.
- Do not weaken owner auth, source validation, timestamp correctness, clip timing verification, browser URL safety, or signed URL/privacy boundaries.
- Do not allow the web client to inject arbitrary prompt bodies directly into jobs; persisted templates are resolved by ID under owner auth.
- Do not duplicate platform/template configuration across clients; the backend caption-template API is the source of truth.
- Keep original source clips and existing clip rendering behavior unchanged.
- Keep user-authored caption prompts bounded and deterministic under tests.
- Build on I11’s segmented Settings/results UI; do not re-solve the full website navigation task here.

## Pointers
- `grand_wizard_backend/platforms.py` — existing platform prompt/caption seam to extend with owner caption templates.
- `grand_wizard_backend/domain.py` — platform/caption text, delivery manifest, and caption template contracts.
- `grand_wizard_backend/ports.py` — job create/advance/delivery DTOs and text generation boundaries.
- `grand_wizard_backend/pipeline.py` — selected-template resolution and text-generation flow.
- `grand_wizard_backend/adapters.py` — Firebase/local persistence and OpenAI/local text generation.
- `grand_wizard_backend/serialization.py` — persisted template, selected-template, caption output, and delivery compatibility.
- `grand_wizard_backend/http_api.py` — owner-gated caption-template routes and selected-template job contract.
- `web/index.html`, `web/app.js`, `web/styles.css`, `web/app.test.js` — Settings template management, selected-template submission, and result caption/download pairing after I11.
- `clients/ios` — future consumer of backend-persisted templates; avoid browser-only contracts.
- `tests/test_http_api.py`, `tests/test_foundation.py` — backend contract/text behavior coverage.

_Promoted from idea I12._

## Blast radius (predicted)

- grand_wizard_backend/platforms.py
- grand_wizard_backend/domain.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/pipeline.py
- grand_wizard_backend/adapters.py
- grand_wizard_backend/serialization.py
- grand_wizard_backend/http_api.py
- web/index.html
- web/app.js
- web/styles.css
- web/app.test.js
- tests/test_http_api.py
- tests/test_foundation.py
