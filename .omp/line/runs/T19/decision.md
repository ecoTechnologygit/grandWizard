# T19 decision

Redesigned the static web client as a dependency-free, hash-navigated operator workspace instead of introducing a frontend framework or routing layer. The three views (`#current-job`, `#previous-clips`, `#settings`) preserve Firebase Hosting compatibility because every deep link still resolves to the same static `index.html` and the client chooses a valid view from the hash.

Settings moved out of the run surface to keep active work focused. Current job and Previous clips now show only concise access prompts with Settings links when backend URL, owner token, or owner id are missing. The existing localStorage keys and bearer/owner-id request contracts are preserved so backend authentication and owner scoping remain unchanged.

Delivery rendering now treats each clip as the primary unit of review: clip download, filename/codecs/bytes, source range, highlight title/reason, and platform captions/tags/copy buttons are rendered together in one card. Full transcript/summary and transcript metadata download remain separate because they are whole-job artifacts, not per-clip captions. The original source download remains available in its own source card with source context and without exposing internal non-browser-readable URIs.

Rejected alternatives:
- Client-side path routing: unnecessary and less Firebase Hosting fallback friendly than hash views.
- A component framework: not needed for the current static console and would add weight/secrets/build complexity.
- Backend contract changes for richer pairing: existing `highlight_id` and source-range data are enough to pair clip assets with captions safely in the browser.
