# Decision log

Append-only, one line each: `T<id> — <decision> — <why>`.

T1 — Use a Python standard-library backend foundation — keeps the first private clipper scaffold runnable and testable without dependency installation or external credentials.
T2 — Use one typed RuntimeSettings shared by local and Firebase routes — prevents auth/config drift while keeping secrets out of health and serialization paths.
T3 — Keep job HTTP routing shared and fail closed for production Firebase runtime construction — local tests need deterministic in-process state, while deployed owner-only endpoints must not silently fall back to empty local stores when Firestore/Storage clients or required production config are absent.
T4 — Keep upload sessions outside the job pipeline — clients upload large videos directly to Storage, while the Function only mints owner-scoped instructions and returns a job-ready source URI.
T5 — Serve the browser console as dependency-free Firebase Hosting static assets — avoids a secret-bearing build step while exercising the live upload/job/delivery API directly from the owner’s browser.
T6 — Bind Firebase Storage resumable sessions to the HTTP Origin header — Google Cloud Storage needs origin context at session creation for browser-readable direct-upload responses while the `/uploads` JSON contract stays metadata-only.
T7 — Production media jobs use Firebase Storage downloads, OpenAI transcription/responses/speech, and ffmpeg temp-file rendering behind explicit production config — deployed non-sample jobs must fail closed without credentials while local dev/tests stay deterministic.
T8 — Clamp only narrow Whisper batch-boundary drift at the transcription adapter — preserves persisted source-range invariants while tolerating encoder/model timestamp rounding.
T9 — Default clips keep original video and audio without generated narration — owner wants short-form source clips plus platform captions, so TTS/mux narration is no longer on the production path.
T9 — Reuse persisted clip_jobs for owner-scoped delivered-results library — avoids duplicating delivery payloads while binding every result/read/advance path to the authenticated owner scope.
T11 — Use UUIDv4-style opaque upload/job IDs behind an injectable generator seam — prevents same-metadata uploads/jobs from overwriting each other while preserving owner-scoped paths and readable filenames.
T14 — Treat backend `failed` job payloads as browser-terminal processing errors — stops infinite advance loops while preserving delivered-result fetching and safe owner-visible failure text.
T17 — Preserve the existing generic `job-process` progress model and strengthen dependency-free web tests — the implementation already emitted the right timeline states, so coverage was the missing contract.
T12 — Advance and persist exactly one expensive pipeline boundary per call — creates an idempotent retry seam for future worker leases while avoiding a scheduler in the checkpoint slice.
T13 — Verify clip timing against source-relative decoded boundaries before upload — reset output PTS and duration checks alone cannot detect keyframe-snapped cuts.
T15 — Store full-text sidecars through `AssetStore` and expose only nullable browser-readable `download_url`s — keeps internal URIs private while making transcript metadata downloadable.
T18 — Reuse Firebase source materializations inside the source loader per pipeline instance — avoids duplicate media downloads without trusting temp files across invocations or owners.
T16 — Keep the iOS client on the existing upload/job/result contract with bearer-only backend requests — direct storage auth stays entirely in the returned upload instructions.
T19 — Use dependency-free hash views for the website workspace — preserves Firebase Hosting fallback while separating current work, previous clips, and settings.
T20 — Resolve caption templates by backend IDs under owner auth instead of job-supplied prompt bodies — keeps owner prompts reusable across clients and prevents cross-owner template inference.
