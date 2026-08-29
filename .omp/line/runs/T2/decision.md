# Decision

Use one typed `RuntimeSettings` dataclass and thread it through the shared HTTP router instead of creating separate local/cloud configuration paths.

## Why
- Local standard-library server and Firebase Functions now call the same `route(...)` function with the same settings/auth behavior, so owner access control cannot drift between runtimes.
- Defaults keep sample/local development runnable without credentials while the health response clearly reports that owner auth, Firebase, and OpenAI readiness are not fully configured.
- Secret-bearing values are stored only on `RuntimeSettings`; health/config serialization exposes booleans and non-secret runtime fields, and the dataclass repr plus `to_primitive` path avoid dumping owner/OpenAI secrets.

## Tradeoffs
- Owner auth remains a direct shared-router token comparison rather than a broader auth framework. That is enough for the current private-owner milestone and avoids premature public-SaaS abstractions.
- The health payload reports readiness booleans only, not Firebase identifiers or model names. This is intentionally conservative until real cloud clients are wired.

## Alternatives rejected
- Duplicating token checks in `main.py` and `server.py` was rejected because it would make local/cloud behavior diverge before upload/download endpoints are added.
- Adding `.env` file loading was rejected because the card forbids new env-loading dependencies and process environment is sufficient for local/Firebase deployment paths.
