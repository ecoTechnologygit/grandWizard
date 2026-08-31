# T20 decision

Backend-persisted caption templates are modeled as owner-scoped records with opaque backend-generated IDs, display metadata, bounded caption prompts, and timestamps. Jobs store selected template snapshots for compatibility but refresh those templates from the owner-private backend store at text-generation time, so generation is still resolved by ID under owner auth and never trusts client-supplied prompt bodies.

The `/jobs` create route authenticates the payload `owner_id` against `RuntimeSettings.owner_id` before constructing `ClipJobCreateRequest` for the pipeline. That duplicates the owner boundary used by template CRUD/read routes and prevents selected template IDs from being resolved under a spoofed payload owner, returning the same non-leaking 404 used for cross-owner resources.

Selected caption templates produce `by_caption_template` outputs beside the existing `by_platform` output map instead of overloading platform IDs. This keeps legacy/default platform captions backward-compatible while allowing caption-only template outputs to carry template id/name/label metadata without adding descriptions, first comments, hashtags, rendering variants, or posting integrations.

The website Settings area uses the backend caption-template API as source of truth. Local storage remains limited to backend URL, owner token, and owner id; prompts are not stored browser-only. Job creation and advancement send only selected `caption_template_ids`, preserving future iPhone/home-network client compatibility.

The local development HTTP server now explicitly implements `PUT` and `DELETE` handlers and forwards them through the same shared `route()` owner-auth path as `GET`/`POST`. This keeps the static website's Settings edit/delete calls valid when pointed at `make dev` without adding a second routing convention.

Rejected alternatives:
- Browser-local templates: rejected because templates must survive browser changes and be shared across owner clients.
- Sending raw prompt bodies in job payloads: rejected because it bypasses owner-gated backend resolution and prompt bounds.
- Reusing platform IDs for templates: rejected because it loses template display metadata and risks confusing default platform behavior.
