# T5 handoff

- Firebase Hosting serves `web/`; deploy with `make deploy-hosting`.
- `web/app.js` intentionally has no dependencies and exports pure helpers for `node web/app.test.js`.
- Browser settings use localStorage keys under `grandWizard.*`; do not move owner token into source or Firebase config.
- The backend token is sent only to `/uploads`, `/jobs`, and `/jobs/{job_id}/delivery`, never to the returned Storage upload URL.
- Duration is required before submit; browser metadata autofills it when possible, otherwise the owner edits seconds manually.
- Platform ids are checkbox values matching `grand_wizard_backend/platforms.py` defaults.
- The direct upload path assumes the backend returns the complete upload method/headers/url contract.
