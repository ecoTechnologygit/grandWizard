# T15 — Expose downloadable transcript and metadata artifacts

status: queued · rework: 0 · created: 2026-08-31T00:17:20.416Z

## Spec

## Goal
Make the existing full-text JSON sidecar genuinely post-ready for the authenticated owner. A delivered job must expose a nullable, browser-readable `download_url` for the artifact that already contains the transcript, summary, timestamped segments, highlight metadata, and platform copy; the owner should be able to download it from the same results card that currently shows the inline transcript/summary and clip links. Generate the URL through the existing `AssetStore.download_url` boundary after the sidecar is stored, carry it through job/delivery serialization, and keep delivery usable when a browser URL cannot be produced.

The first deliverable is the existing JSON transcript/summary/metadata sidecar only. Do not add social posting or new caption-file formats (SRT/VTT/etc.) in this task.

## Acceptance criteria
- **Artifact generation and URL contract:** `FullTextOutputArtifact` has an additive optional `download_url` field serialized as `download_url` (or `null` when unavailable), while its storage `uri` remains available to backend code. Every text-generation path that persists the JSON sidecar (production/OpenAI and deterministic/local) obtains the URL via `AssetStore.download_url` or the shared equivalent; the sidecar bytes still contain the existing transcript, summary, timestamped segment, highlight, and platform-copy data. A missing object, missing token, unsupported URI, or URL-generation failure leaves the artifact/delivery intact with `download_url: null` rather than failing the job or exposing a raw `gs://`/other storage URI as a browser link.
- **Serialization and API payloads:** Encoding and decoding include the field, with decoding tolerant of jobs written before this field existed (missing and explicit `null` both become `None`). A delivered owner's job/state, `/delivery`, and `/result` payloads preserve the same URL value in `full_text_output`; the URL must be an HTTPS/HTTP (or the existing explicitly supported local development scheme) browser-readable URL, never an internal storage URI.
- **Console download action:** When `full_text_output.download_url` is browser-readable, the transcript/summary card renders an explicit `Download transcript/metadata` anchor with the escaped URL, a stable JSON download filename, and the existing safe new-tab/download behavior. Inline summary/transcript rendering and clip/source download actions remain unchanged. The action must not use `full_text_output.uri` as a fallback.
- **Unavailable-link handling:** When the URL is absent, blank, non-browser-readable, or URL generation failed, the card renders a disabled/unavailable message (no `href`, no clickable download control, and no raw storage URI) while retaining the inline transcript/summary and other available assets. The same handling applies to any future sidecar link rendered through the shared path.
- **Owner/private access:** Existing bearer/header owner authentication, owner-id scoping, delivered-state checks, and 404 behavior remain in force for state/delivery/result reads. An authenticated owner can receive only that owner's artifact URL; unauthenticated, wrong-owner, or cross-owner requests cannot obtain the sidecar URL or its metadata, and no new public artifact endpoint or auth bypass is introduced. Signed/object URLs must use the existing asset-store access policy.
- **Focused tests:** Add/update backend tests covering URL derivation for persisted local/Firebase artifacts, JSON encode/decode and API propagation, nullable/unavailable URL behavior, and cross-owner/unauthorized non-disclosure. Add/update `web/app.test.js` coverage for a rendered JSON download link (URL escaping, filename, label, and inline content), plus null/non-browser URL rendering with no `href` or raw URI. Run only the focused backend and web test files touched by this change.

## Constraints
- Keep the change additive and backward-compatible for persisted jobs; do not rename/remove `uri` or alter the existing delivery/result route contract beyond the nullable URL field.
- Use `AssetStore.download_url` rather than constructing provider-specific URLs in the domain or web layer. Never turn `gs://`, `file://`, or another internal URI into a browser action unless it is already an explicitly supported local-development URL under the existing browser-openability policy.
- URL unavailability must be non-fatal and visible as a deterministic disabled state; it must not suppress transcript, summary, clips, or captions.
- Preserve current owner authentication and privacy boundaries; do not log, echo, or expose owner tokens, and do not add public sharing or social-posting behavior.
- Limit the first deliverable to the existing `application/json` transcript/summary/metadata artifact. SRT/VTT, separate caption exports, and new social integrations are out of scope.

## Pointers
- `grand_wizard_backend/domain.py:197-210` — `FullTextOutputArtifact` contract.
- `grand_wizard_backend/ports.py:243-253,298-305` — `AssetStore`/text-generation/delivery boundaries.
- `grand_wizard_backend/adapters.py:88-212,472-568,776-873,1115-1121,1269-1318` — local/Firebase stores, clip URL precedent, OpenAI JSON sidecar persistence, URL helper, deterministic generator, and delivery service.
- `grand_wizard_backend/serialization.py:31-46,113-140,164-177` — primitive encoding and full-text/delivery decoding.
- `grand_wizard_backend/http_api.py:61-104,224-323` — owner-gated delivery/result responses and browser URL policy.
- `web/app.js:437-525` — results card, source/clip download rendering, and unavailable-link precedent.
- `tests/test_production_media_pipeline.py:51-82,343-406`, `tests/test_http_api.py:80-341,706-765`, `web/app.test.js:95-311` — focused backend and browser contract tests to extend.

_Promoted from idea I7._

## Blast radius (predicted)

- grand_wizard_backend/domain.py
- grand_wizard_backend/ports.py
- grand_wizard_backend/adapters.py
- grand_wizard_backend/serialization.py
- grand_wizard_backend/http_api.py
- web/app.js
- tests/test_production_media_pipeline.py
- tests/test_http_api.py
- web/app.test.js
