# Vision — north star

Grand Wizard is an AI Clipper: a production-grade, single-operator video service
that turns long-form footage into post-ready highlight clips with accurate
transcripts, platform-specific captions, and downloadable metadata. The
improvement scout evaluates the repo against this file and files `vision`
findings for the largest product gaps.

## North star

Ingest a long video from the owner’s browser, iPhone TestFlight app, or private
home-network path into a Firebase-hosted backend that does not depend on the
owner’s computer staying online. The service should extract and transcribe audio,
identify the moments worth posting, cut the source video to those timestamped
highlights, add narration when configured, and return clips plus text that are
ready to download and publish. The system should feel like a dependable private
production tool: clear job state, recoverable failures, repeatable output, and no
manual timestamp hunting.

## Primary workflow

1. **Ingest video** — accept large video uploads from the private browser app,
   iPhone TestFlight app, and owner-only home-network access path.
2. **Extract audio** — process the full audio or deterministic batches when the
   source is too large for a single transcription pass.
3. **Transcribe with Whisper** — use OpenAI Whisper-compatible transcription and
   preserve accurate timestamps for the source media.
4. **Select highlights** — identify important, interesting, milestone moments
   from the transcript/audio context and produce timestamped clip plans.
5. **Cut video clips** — render highlight videos from the original source using
   the selected timestamp ranges.
6. **Attach narration** — add configured narration to generated clips without
   destroying the original media reference.
7. **Generate text outputs** — produce both a full transcript/summary artifact
   and platform-specific highlight copy suitable for posting.
8. **Deliver assets** — expose rendered clips, transcript artifacts, platform
   metadata, and download actions in the app.

## Pillars (ranked)

1. **Timestamp correctness** — transcript segments, selected highlights, clip
   cuts, narration timing, and metadata must stay aligned with the source video.
2. **Production job reliability** — ingestion, batching, transcription, clipping,
   narration, and uploads are resumable, observable, and safe to retry.
3. **Platform-extensible copy** — each posting platform has its own prompt/config
   for highlight text; adding a new platform must not require rewriting the core
   pipeline.
4. **Private cloud-first access** — Firebase-backed Functions, state, and storage
   serve the owner’s browser workflow and single-phone TestFlight app before any
   public multi-user SaaS assumptions.
5. **Maintainer clarity** — media pipeline stages, job state transitions, data
   contracts, and failure modes are named plainly and covered by deterministic
   tests.
6. **Post-ready output quality** — clips should be useful without manual cleanup:
   readable metadata, clear filenames, usable captions/copy, and obvious download
   actions.

## Non-goals

- Public multi-tenant SaaS, team workspaces, billing, or marketplace features.
- Social-platform auto-posting before downloadable clips and metadata are solid.
- Speculative platform integrations that cannot be described as prompt/config.
- Editing workflows unrelated to AI-selected highlight clipping.
- Hiding failed media jobs behind placeholders, mocks, or no-op fallbacks.
