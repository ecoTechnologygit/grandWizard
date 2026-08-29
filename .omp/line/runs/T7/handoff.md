# T7 handoff

- Production `/jobs` now fails closed without `OPENAI_API_KEY`; `/uploads` only needs Firebase base config.
- Production media sources must be `gs://<configured bucket>/uploads/<safe owner>/...` video objects.
- `FfmpegMediaProcessor` depends on the same instance retaining local rendered paths between render and narration mux.
- OpenAI Responses validators intentionally reject unknown platform ids and missing per-platform copy.
- Adding a platform remains a `PlatformTextConfig` change; the OpenAI prompt/schema derives from configs.
- Live verification still needs deployed env config and real Firebase Storage source video; tests use fakes only.
