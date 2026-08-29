# T1 — Scaffold AI Clipper project foundation

status: queued · rework: 0 · created: 2026-08-29T04:24:55.668Z

## Spec

# Goal
Create the initial production-oriented project foundation for Grand Wizard, the private AI Clipper service. The first deliverable should make the repo runnable and testable while establishing the core backend contracts for video ingestion, audio extraction/transcription, highlight planning, clipping, narration, platform-specific text generation, Firebase-backed job state, and asset delivery.

# Acceptance criteria
- Repository has a clear app structure for the backend service and future iPhone/TestFlight client integration, with entry points discoverable from the repo root.
- A local development command starts the backend service without requiring OpenAI, Firebase, or media-processing credentials.
- A focused test command runs deterministic tests for the foundation.
- Core domain contracts are implemented as real typed code, not prose-only documentation:
  - media asset/source identifiers
  - clip job lifecycle and states
  - transcript segment timestamps
  - highlight timestamp ranges
  - rendered clip asset metadata
  - platform text prompt/config shape
  - full-text output vs highlight-text output artifacts
- The job state model represents the primary workflow from the vision: ingest video → extract audio/batches → transcribe → select highlights → cut clips → attach narration → generate text outputs → deliver assets.
- Platform extensibility is represented by a config/registry shape where a new platform can be added by configuration/prompt description without changing the core pipeline contract.
- Firebase integration is shaped behind a concrete boundary suitable for Firestore/Storage, but local development uses a deterministic local implementation so tests do not need network access.
- Media processing and OpenAI Whisper/TTS calls are shaped behind concrete boundaries with explicit request/response types; no fake production fallbacks may be wired into the real runtime path.
- Include at least one end-to-end local smoke path that creates a sample clip job using deterministic local inputs and verifies state transitions plus generated metadata/text artifacts.
- Update `.omp/line/context/repo-map.md` with the new app layout and commands after the scaffold exists.

# Constraints
- Follow `.omp/line/context/vision.md`: timestamp correctness, production job reliability, platform-extensible copy, private owner-first access, maintainer clarity, and post-ready output quality.
- Follow `.omp/line/context/conventions.md`: readable direct code first; avoid unnecessary allocations, repeated media scans, and needless transcript/metadata copies.
- Prefer boring, maintainable project structure over speculative abstractions.
- Do not implement public SaaS, billing, team workspaces, or social-platform auto-posting.
- Do not ship TODO stubs, no-op fallbacks, or placeholder behavior as completed production code.
- Do not require real Firebase/OpenAI credentials for local tests.
- Keep the initial scaffold small enough that every introduced module has a tested purpose.

# Pointers
- Product vision: `.omp/line/context/vision.md`
- Coding conventions: `.omp/line/context/conventions.md`
- Repo map to update: `.omp/line/context/repo-map.md`
- Current repo is metadata-only; this task should establish the first runnable project structure.

# Suggested blast radius
- Project root config/build files
- Backend service source tree
- Backend tests
- `.omp/line/context/repo-map.md`

## Blast radius (predicted)

- .
- backend
- src
- tests
- .omp/line/context/repo-map.md
