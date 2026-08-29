# T7 decision

Production media jobs now use a clean production graph rather than swapping individual deterministic adapters:

- Firebase Storage source loader validates `gs://` scheme, configured bucket, owner-scoped `uploads/<owner>/...` path, safe path segments, and video content type before downloading the source into the runtime temp directory.
- ffmpeg processing works from temp files and uploads rendered outputs via `AssetStore.put_file`, avoiding full uploaded-video byte copies in Python memory. Audio extraction creates timestamped WAV batch files; clip render metadata is copied from the selected highlight range; narration muxing uses the local rendered clip and local OpenAI speech output.
- OpenAI transcription remains a Whisper-compatible adapter with `verbose_json` segment timestamps shifted by batch start.
- OpenAI Responses highlight selection and text generation are separate pipeline ports so the existing workflow states remain intact. Both call `responses.create` with strict JSON schema contracts and validate ranges, platform ids, captions, headline requirements, and segment references before returning pipeline mutations.
- Production runtime now requires Firebase base config plus `OPENAI_API_KEY`/model settings for media jobs; upload-session creation only requires Firebase base config because it does not call OpenAI.
- Local/default runtime remains fully deterministic and credential-free.

Rejected alternatives:

- Routing uploads through HTTP/backend routes was rejected because direct-to-Storage upload is an existing decision and constraint.
- Storing downloaded source bytes in `AssetStore` or passing video bytes through adapters was rejected to avoid avoidable full-video memory copies.
- Faking narration on OpenAI speech errors was rejected; production fails rather than silently generating placeholder narration.
