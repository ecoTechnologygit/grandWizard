# T3 handoff

- `route(...)` owns all non-health owner auth and safe JSON/error handling for `/jobs*` routes.
- `make_handler(...)` captures one runtime pipeline per local server process; pass a factory in tests when isolation is required.
- `ClipJobCreateRequest` is the typed uploaded-video reference contract; platform selection is optional and currently supports default configs or explicit `platform_ids`.
- Production runtime creation must inject Firestore and Storage clients; missing production config/clients raises `RuntimeConfigurationError` and returns a safe 503 through HTTP.
- Firebase `main.api` passes request bodies into the shared router and supplies Firebase client factories.
- Real ffmpeg/OpenAI processing remains intentionally unwired; deterministic components still run the observable route contracts.
