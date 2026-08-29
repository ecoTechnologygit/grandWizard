# T5 decision

- Built the browser console as dependency-free static assets in `web/` so Firebase Hosting can serve it without a bundler, package manager, or secret-bearing build step.
- Chose an industrial darkroom/media-operations visual direction: brass signal panels, dense run telemetry, and post-production cards. This matches a private operator console better than a generic SaaS upload page.
- Kept backend URL, owner token, and owner id in browser localStorage only; no token or backend secret is embedded in source or hosting config.
- Used the live backend contract directly: `POST /uploads` receives only metadata, the selected file is sent to the returned direct Storage URL with returned method/headers, then `POST /jobs` and `GET /jobs/{job_id}/delivery` render the returned delivery artifacts.
- Added a Node stdlib smoke test for the JavaScript contract rather than browser automation because the app is vanilla DOM code and the critical blocker is request sequencing/payload safety.
- Kept `make deploy` scoped to Functions to avoid surprising existing deploy behavior; added explicit hosting commands (`make deploy-hosting`, `make emulate-hosting`) and matching pyproject metadata.
