# T20 handoff

- Caption templates live behind `/caption-templates` and are owner-scoped by `RuntimeSettings.owner_id`; clients must send owner auth and selected IDs only.
- `/jobs` create must stay owner-scoped at the HTTP boundary before `pipeline.create()`; selected template resolution must never trust a payload owner that differs from `RuntimeSettings.owner_id`.
- `ClipJob.selected_caption_templates` is backward-compatible snapshot state; the pipeline refreshes selected templates from the store immediately before text generation.
- Template captions serialize under `highlight_text_outputs[].by_caption_template`; default legacy platform captions remain under `by_platform`.
- The website stores access settings locally, but not caption prompts; Settings CRUD talks to the backend source of truth.
- Local `make_handler()` supports `PUT`/`DELETE` for `/caption-templates/{id}`; keep future HTTP verbs forwarding through `route()` so local server and Firebase routing stay aligned.
- This task intentionally did not add render variants, descriptions, first comments, hashtags, social posting, accounts, teams, or billing.
