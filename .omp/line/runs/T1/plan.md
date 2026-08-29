# Plan

## Approach
- Build a small standard-library Python backend package under `grand_wizard_backend` so the repo is runnable and testable without dependency installation.
- Define core typed domain contracts for media identifiers, clip job lifecycle, timestamped transcripts/highlights, rendered assets, and platform text artifacts.
- Implement concrete boundaries for job state/assets, media processing, transcription, narration, and text generation, with deterministic local adapters selected only by local development configuration.
- Provide a local pipeline smoke path that runs the full workflow from ingest through delivery and exposes it through the backend HTTP entry point.
- Add root entry points (`Makefile`, `pyproject.toml`) and reserve a future iPhone/TestFlight client directory.
- Update `.omp/line/context/repo-map.md` after the scaffold exists.

## Files to touch
- `pyproject.toml`, `Makefile`
- `grand_wizard_backend/**`
- `clients/ios/.gitkeep`
- `tests/**`
- `.omp/line/context/repo-map.md`
- `.omp/line/runs/T1/{plan,decision,handoff}.md`

## Test plan
- Run the focused deterministic foundation tests with `python3 -m unittest discover -s tests`.
- Run the local dev/start smoke path with `python3 -m grand_wizard_backend --smoke` to verify the backend can execute without OpenAI/Firebase/media credentials.
