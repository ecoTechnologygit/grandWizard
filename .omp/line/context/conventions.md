# Conventions

Patterns builders MUST follow in this repo. Maintained by the line orchestrator.
Keep under ~150 lines; compact, don't accumulate.

- Prefer readable, direct code over clever abstractions; names should make media
  pipeline stages, job states, and data contracts obvious at the callsite.
- Keep hot paths fast: avoid unnecessary allocations, repeated media scans,
  needless copies of transcripts/metadata, and work that should be streamed or
  batched.
- Optimize only after the straightforward implementation is correct and covered;
  when performance matters, document the invariant the optimization relies on.
